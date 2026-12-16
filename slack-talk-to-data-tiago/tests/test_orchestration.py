"""Tests for the LangGraph question graph. The Engine and LLM check are faked."""

import json
import threading
import time

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from slack_talk_to_data.engine import EngineResult
from slack_talk_to_data.interpreter import Classification
from slack_talk_to_data.interpreter.guardrails import (
    CHECK_FAILED,
    DATA_QUESTION,
    OFF_TOPIC,
    REFUSALS,
)
from slack_talk_to_data.interpreter.input_taker import EMPTY_MESSAGE
from slack_talk_to_data.orchestration import build_graph, nodes, run_question
from slack_talk_to_data.output_validation.verifier import CANNOT_ANSWER


class Dataset:
    """Stands in for a VirtualDataFrame, which carries DB credentials."""

    password = "secret"

    def __init__(self, name):
        self.name = name


DATASETS = {name: Dataset(name) for name in ["users", "subscriptions", "payments"]}


class FakeClassify:
    def __init__(self, result=Classification(DATA_QUESTION, ("users",), False)):
        self.result = result

    def __call__(self, question):
        return self.result


@pytest.fixture
def engine(monkeypatch):
    """Fake the Engine's ask() and record each call."""
    calls = []

    def install(result):
        def fake_ask(question, datasets, wants_chart=False):
            calls.append((question, [d.name for d in datasets], wants_chart))
            return result

        monkeypatch.setattr(nodes, "ask", fake_ask)
        return calls

    return install


def make_graph(classification=None):
    classify = FakeClassify(classification) if classification else FakeClassify()
    return build_graph(DATASETS, classify, checkpointer=InMemorySaver())


@pytest.fixture
def graph():
    return make_graph()


def test_text_answer_runs_through_every_subsystem(engine, graph):
    calls = engine(EngineResult(kind="text", text="31165", value_type="number"))

    state = run_question(graph, "  How many users?  ", thread_id="t1")

    assert calls == [("How many users?", ["users"], False)]
    assert state["reply_text"] == "31165"
    assert state["reply_chart_path"] is None


def test_engine_receives_only_the_selected_tables(engine):
    calls = engine(EngineResult(kind="text", text="ok"))
    graph = make_graph(Classification(DATA_QUESTION, ("subscriptions", "payments")))

    run_question(graph, "ARPPU in 2025?", thread_id="t1")

    assert calls[0][1] == ["subscriptions", "payments"]


def test_wants_chart_reaches_the_engine(engine):
    calls = engine(EngineResult(kind="chart", chart_path="exports/charts/c.png"))
    graph = make_graph(Classification(DATA_QUESTION, ("payments",), True))

    state = run_question(graph, "Plot revenue", thread_id="t1")

    assert calls[0][2] is True
    assert state["reply_chart_path"] == "exports/charts/c.png"


def test_engine_falls_back_to_all_tables_if_none_selected(engine, graph):
    calls = engine(EngineResult(kind="text", text="ok"))
    reason = nodes.make_reason_node(DATASETS)

    reason({"question": "q", "tables": []})

    assert calls[0][1] == list(DATASETS)


def test_engine_error_becomes_cannot_answer(engine, graph):
    engine(EngineResult(kind="error", error="column not found"))

    state = run_question(graph, "Revenue?", thread_id="t1")

    assert state["reply_text"] == CANNOT_ANSWER
    assert "column not found" not in state["reply_text"]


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


def test_earlier_question_in_a_thread_does_not_leak_into_the_next(engine, graph):
    engine(EngineResult(kind="chart", chart_path="c.png"))
    chart_graph = build_graph(
        DATASETS,
        FakeClassify(Classification(DATA_QUESTION, ("payments",), True)),
        checkpointer=InMemorySaver(),
    )
    run_question(chart_graph, "Plot revenue", thread_id="t1")

    state = run_question(chart_graph, "", thread_id="t1")

    assert state["reply_text"] == EMPTY_MESSAGE
    assert state["engine_result"] is None
    assert state["tables"] == []
    assert state["wants_chart"] is False
    assert state["reply_chart_path"] is None


def test_threads_are_kept_apart(engine, graph):
    engine(EngineResult(kind="text", text="31165"))
    run_question(graph, "How many users?", thread_id="t1")

    state = run_question(graph, "", thread_id="t2")

    assert state["reply_text"] == EMPTY_MESSAGE
    t1 = graph.get_state({"configurable": {"thread_id": "t1"}}).values
    assert t1["reply_text"] == "31165"


def test_checkpointed_state_is_plain_data_with_table_names_only(engine, graph):
    engine(
        EngineResult(
            kind="text",
            text="table",
            table=[{"country": "PT", "revenue_usd": 10.5}],
            code="SELECT 1",
        )
    )
    run_question(graph, "Revenue by country", thread_id="t1")

    saved = graph.get_state({"configurable": {"thread_id": "t1"}}).values

    dumped = json.dumps(saved)  # raises if anything is not plain data
    assert "secret" not in dumped
    assert saved["tables"] == ["users"]
    assert saved["engine_result"]["table"] == [{"country": "PT", "revenue_usd": 10.5}]


def test_graph_works_without_a_checkpointer(engine):
    engine(EngineResult(kind="text", text="ok"))
    graph = build_graph(DATASETS, FakeClassify())

    state = graph.invoke({"message": "How many users?"})

    assert state["reply_text"] == "ok"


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
