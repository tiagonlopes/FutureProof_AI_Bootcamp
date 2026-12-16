"""Tests for the LangGraph question graph. The Engine and LLM check are faked."""

import json
import threading
import time

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from slack_talk_to_data.engine import EngineResult
from slack_talk_to_data.interpreter import Classification
from slack_talk_to_data.interpreter.guardrails import (
    BULK_EXPORT,
    CHECK_FAILED,
    DATA_QUESTION,
    FUTURE_PERIOD,
    OFF_TOPIC,
    REFUSALS,
)
from slack_talk_to_data.interpreter.input_taker import EMPTY_MESSAGE
from slack_talk_to_data.orchestration import build_graph, nodes, run_question
from slack_talk_to_data.output_validation import OutputGuard
from slack_talk_to_data.output_validation.reply import CANNOT_ANSWER
from slack_talk_to_data.output_validation.verifier import UNBACKED_NUMBER


class Dataset:
    """Stands in for a VirtualDataFrame, which carries DB credentials."""

    password = "secret"

    def __init__(self, name):
        self.name = name


DATASETS = {name: Dataset(name) for name in ["users", "subscriptions", "payments"]}
CONTACT = "Tiago Lopes"


def answer(
    text="31165",
    value_type="number",
    sql="SELECT COUNT(*) FROM users",
    evidence=(31165.0,),
    **kwargs,
):
    """An Engine result backed by a recorded query, so it passes the verifier."""
    return EngineResult(
        kind=kwargs.pop("kind", "text"),
        text=text,
        value_type=value_type,
        queries=[{"sql": sql, "columns": ["n"], "row_count": 1}],
        evidence=list(evidence),
        **kwargs,
    )


def cut_table():
    """A 365-row table answer: Slack shows 20 rows and keeps the SQL."""
    rows = [{"day": f"2025-01-{i:02d}", "n": i} for i in range(1, 31)]
    sql = "SELECT signup_date AS day, COUNT(*) AS n FROM users GROUP BY 1"
    return answer(
        text="", value_type="dataframe", sql=sql, table=rows, table_row_count=365
    )


@pytest.fixture
def png(tmp_path):
    path = tmp_path / "c.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 10)
    return str(path)


class FakeClassify:
    def __init__(self, result=Classification(DATA_QUESTION, ("users",), False)):
        self.result = result

    def __call__(self, question):
        return self.result


@pytest.fixture
def engine(monkeypatch):
    """Fake the Engine's ask() and record each call. Several results are
    returned one per call (for retries); the last one repeats."""
    calls = []
    todays = []

    def install(*results):
        def fake_ask(question, datasets, wants_chart=False, today=None):
            calls.append((question, [d.name for d in datasets], wants_chart))
            todays.append(today)
            return results[min(len(calls), len(results)) - 1]

        monkeypatch.setattr(nodes, "ask", fake_ask)
        install.todays = todays
        return calls

    return install


def make_graph(classification=None, guard=None):
    classify = FakeClassify(classification) if classification else FakeClassify()
    return build_graph(
        DATASETS,
        classify,
        output_guard=guard,
        contact=CONTACT,
        checkpointer=InMemorySaver(),
    )


@pytest.fixture
def graph():
    return make_graph()


def test_text_answer_runs_through_every_subsystem(engine, graph):
    calls = engine(answer())

    state = run_question(graph, "  How many users?  ", thread_id="t1")

    assert calls == [("How many users?", ["users"], False)]
    assert state["reply_text"] == "31,165\n_Source: users_"
    assert state["reply_chart_path"] is None
    assert state["attempts"] == 0


def test_engine_receives_only_the_selected_tables(engine):
    calls = engine(answer())
    graph = make_graph(Classification(DATA_QUESTION, ("subscriptions", "payments")))

    run_question(graph, "ARPPU in 2025?", thread_id="t1")

    assert calls[0][1] == ["subscriptions", "payments"]


def test_wants_chart_reaches_the_engine(engine, png):
    calls = engine(
        answer(
            kind="chart",
            text="",
            value_type="chart",
            chart_path=png,
            sql="SELECT 1 FROM payments",
        )
    )
    graph = make_graph(Classification(DATA_QUESTION, ("payments",), True))

    state = run_question(graph, "Plot revenue", thread_id="t1")

    assert calls[0][2] is True
    assert state["reply_chart_path"] == png
    assert state["reply_text"].endswith("_Source: payments_")


def test_the_engine_gets_the_analysis_date(engine):
    engine(EngineResult(kind="text", text="ok"))
    dated = build_graph(
        DATASETS, FakeClassify(), checkpointer=InMemorySaver(), today="2026-09-26"
    )

    run_question(dated, "How many active users?", thread_id="t1")

    # The answer has no query, so it is retried: every Engine run gets the date.
    assert engine.todays == ["2026-09-26", "2026-09-26"]


def test_engine_falls_back_to_all_tables_if_none_selected(engine, graph):
    calls = engine(EngineResult(kind="text", text="ok"))
    reason = nodes.make_reason_node(DATASETS)

    reason({"question": "q", "tables": []})

    assert calls[0][1] == list(DATASETS)


def test_engine_error_retries_once_with_all_tables_then_cannot_answer(engine, graph):
    calls = engine(EngineResult(kind="error", error="column not found"))

    state = run_question(graph, "Revenue?", thread_id="t1")

    assert [c[1] for c in calls] == [["users"], list(DATASETS)]
    assert state["reply_text"] == CANNOT_ANSWER
    assert "column not found" not in state["reply_text"]
    assert state["attempts"] == 1


def test_unbacked_number_retries_and_the_second_answer_is_posted(engine, graph):
    calls = engine(answer(text="About 40,000 users", value_type="string"), answer())

    state = run_question(graph, "How many users?", thread_id="t1")

    assert len(calls) == 2
    assert state["reply_text"] == "31,165\n_Source: users_"
    assert state["verification"] is None


def test_two_failed_checks_give_cannot_answer_and_log_the_reason(engine, graph):
    calls = engine(answer(text="About 40,000 users", value_type="string"))

    state = run_question(graph, "How many users?", thread_id="t1")

    assert len(calls) == 2
    assert state["reply_text"] == CANNOT_ANSWER
    assert state["verification"] == UNBACKED_NUMBER


def test_attempts_reset_for_the_next_question_in_a_thread(engine, graph):
    engine(
        EngineResult(kind="error", error="x"),
        EngineResult(kind="error", error="x"),
        answer(),
    )
    run_question(graph, "Revenue?", thread_id="t1")

    state = run_question(graph, "How many users?", thread_id="t1")

    assert state["attempts"] == 0
    assert state["reply_text"] == "31,165\n_Source: users_"


def test_full_data_follow_up_gets_the_sql_and_the_contact(engine, graph):
    table = cut_table()
    engine(table)
    first = run_question(graph, "Sessions per day in 2025", thread_id="t1")
    assert "Showing 20 of 365 rows" in first["reply_text"]

    state = run_question(graph, "full data", thread_id="t1")

    sql = table.queries[0]["sql"]
    assert state["reply_text"] == (
        "Here is the query behind that table (365 rows):\n"
        f"```\n{sql}\n```\n"
        "For the complete dataset, please contact Tiago Lopes."
    )


def test_full_data_in_another_thread_has_no_table_to_complete(engine, graph):
    engine(cut_table())
    run_question(graph, "Sessions per day in 2025", thread_id="t1")

    state = run_question(graph, "full data", thread_id="t2")

    assert state["reply_text"].startswith("There's no cut-off table in this thread")
    assert state["reply_text"].endswith("please contact Tiago Lopes.")


def test_cut_table_survives_a_refusal_but_not_a_new_answer(engine, graph):
    engine(cut_table(), answer())
    run_question(graph, "Sessions per day in 2025", thread_id="t1")

    run_question(graph, "What is the email of user 123?", thread_id="t1")
    kept = run_question(graph, "full data", thread_id="t1")
    run_question(graph, "How many users?", thread_id="t1")
    after_answer = run_question(graph, "full data", thread_id="t1")

    assert kept["reply_text"].startswith("Here is the query behind that table")
    assert after_answer["reply_text"].startswith("There's no cut-off table")


def test_bulk_export_names_the_contact(engine, graph):
    calls = engine(answer())

    state = run_question(graph, "Export all users as CSV", thread_id="t1")

    assert calls == []
    assert state["reply_text"] == (
        REFUSALS[BULK_EXPORT] + " For full datasets, please contact Tiago Lopes."
    )


@pytest.mark.parametrize("category", [OFF_TOPIC, CHECK_FAILED])
def test_llm_refusal_skips_the_engine_and_says_why(engine, category):
    calls = engine(EngineResult(kind="text", text="should not run"))
    graph = make_graph(Classification(category))

    state = run_question(graph, "What's the weather?", thread_id="t1")

    assert calls == []
    assert state["reply_text"] == REFUSALS[category]
    assert state["refusal_category"] == category


def test_rule_refusal_skips_the_engine(engine, graph):
    calls = engine(EngineResult(kind="text", text="should not run"))

    state = run_question(graph, "What is the email of user 123?", thread_id="t1")

    assert calls == []
    assert state["refusal_category"] == "personal_data"


def test_empty_message_gets_a_reply(engine, graph):
    calls = engine(EngineResult(kind="text", text="should not run"))

    state = run_question(graph, "   ", thread_id="t1")

    assert calls == []
    assert state["reply_text"] == EMPTY_MESSAGE
    assert state["engine_result"] is None


def test_earlier_question_in_a_thread_does_not_leak_into_the_next(engine, png):
    engine(
        answer(
            kind="chart",
            text="",
            value_type="chart",
            chart_path=png,
            sql="SELECT 1 FROM payments",
        )
    )
    chart_graph = make_graph(Classification(DATA_QUESTION, ("payments",), True))
    run_question(chart_graph, "Plot revenue", thread_id="t1")

    state = run_question(chart_graph, "", thread_id="t1")

    assert state["reply_text"] == EMPTY_MESSAGE
    assert state["engine_result"] is None
    assert state["tables"] == []
    assert state["wants_chart"] is False
    assert state["reply_chart_path"] is None


def test_threads_are_kept_apart(engine, graph):
    engine(answer())
    run_question(graph, "How many users?", thread_id="t1")

    state = run_question(graph, "", thread_id="t2")

    assert state["reply_text"] == EMPTY_MESSAGE
    t1 = graph.get_state({"configurable": {"thread_id": "t1"}}).values
    assert t1["reply_text"] == "31,165\n_Source: users_"


def test_checkpointed_state_is_plain_data_with_table_names_only(engine):
    engine(cut_table())
    graph = make_graph(guard=OutputGuard(["guarded-secret-value"]))
    run_question(graph, "Sessions per day", thread_id="t1")

    saved = graph.get_state({"configurable": {"thread_id": "t1"}}).values

    dumped = json.dumps(saved)  # raises if anything is not plain data
    assert "secret" not in dumped  # no dataset credentials, no guard values
    assert saved["tables"] == ["users"]
    assert saved["engine_result"]["table_row_count"] == 365
    assert saved["last_truncated"]["row_count"] == 365


def test_graph_works_without_a_checkpointer(engine):
    engine(answer())
    graph = build_graph(DATASETS, FakeClassify())

    state = graph.invoke({"message": "How many users?"})

    assert state["reply_text"] == "31,165\n_Source: users_"


class CrashingGraph:
    def invoke(self, *args, **kwargs):
        raise RuntimeError("boom")


def test_crash_in_the_graph_still_returns_the_validated_reply():
    state = run_question(CrashingGraph(), "How many users?", thread_id="t1")

    assert state == {"reply_text": CANNOT_ANSWER, "reply_chart_path": None}


class SlowGraph:
    """Records how many invocations overlap."""

    def __init__(self):
        self.running = 0
        self.max_running = 0
        self.guard = threading.Lock()

    def invoke(self, *args, **kwargs):
        with self.guard:
            self.running += 1
            self.max_running = max(self.max_running, self.running)
        time.sleep(0.05)
        with self.guard:
            self.running -= 1
        return {"reply_text": "ok", "reply_chart_path": None}


def _run_together(graph, thread_ids):
    workers = [
        threading.Thread(target=run_question, args=(graph, "q", tid))
        for tid in thread_ids
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()


def test_two_messages_in_one_thread_run_one_after_the_other():
    graph = SlowGraph()
    _run_together(graph, ["same", "same"])
    assert graph.max_running == 1


def test_different_threads_can_run_at_the_same_time():
    graph = SlowGraph()
    _run_together(graph, ["a", "b"])
    assert graph.max_running == 2


def test_future_period_skips_the_engine_and_names_the_date(engine):
    calls = engine(EngineResult(kind="text", text="0"))
    dated = build_graph(
        DATASETS,
        FakeClassify(Classification(DATA_QUESTION, ("payments",), False, "2026-12-01")),
        checkpointer=InMemorySaver(),
        today="2026-09-26",
    )

    state = run_question(dated, "What is the revenue for Dec 2026?", thread_id="t1")

    assert calls == []
    assert state["refusal_category"] == FUTURE_PERIOD
    assert state["reply_text"].startswith("I can't answer about dates after 2026-09-26")
