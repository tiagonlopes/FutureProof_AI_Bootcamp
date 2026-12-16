"""Tests for the LangGraph question graph. The Engine is faked: no OpenAI or DB."""

import json
import threading
import time

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from slack_talk_to_data.engine import EngineResult
from slack_talk_to_data.interpreter.input_taker import EMPTY_MESSAGE
from slack_talk_to_data.orchestration import build_graph, nodes, run_question
from slack_talk_to_data.output_validation.verifier import CANNOT_ANSWER


class Dataset:
    """Stands in for a VirtualDataFrame, which carries DB credentials."""

    password = "secret"


DATASETS = [Dataset(), Dataset()]


@pytest.fixture
def engine(monkeypatch):
    """Fake the Engine's ask() and record each call."""
    calls = []

    def install(result):
        def fake_ask(question, datasets):
            calls.append((question, datasets))
            return result

        monkeypatch.setattr(nodes, "ask", fake_ask)
        return calls

    return install


@pytest.fixture
def graph():
    return build_graph(DATASETS, checkpointer=InMemorySaver())


def test_text_answer_runs_through_every_subsystem(engine, graph):
    calls = engine(EngineResult(kind="text", text="31165", value_type="number"))

    state = run_question(graph, "  How many users?  ", thread_id="t1")

    assert calls == [("How many users?", DATASETS)]
    assert state["reply_text"] == "31165"
    assert state["reply_chart_path"] is None


def test_chart_answer_reaches_the_reply(engine, graph):
    engine(EngineResult(kind="chart", chart_path="exports/charts/c.png"))

    state = run_question(graph, "Plot revenue", thread_id="t1")

    assert state["reply_chart_path"] == "exports/charts/c.png"


def test_engine_error_becomes_cannot_answer(engine, graph):
    engine(EngineResult(kind="error", error="column not found"))

    state = run_question(graph, "Revenue?", thread_id="t1")

    assert state["reply_text"] == CANNOT_ANSWER
    assert "column not found" not in state["reply_text"]


def test_refusal_skips_the_engine_but_still_gets_a_reply(engine, graph):
    calls = engine(EngineResult(kind="text", text="should not run"))

    state = run_question(graph, "   ", thread_id="t1")

    assert calls == []
    assert state["reply_text"] == EMPTY_MESSAGE
    assert state["engine_result"] is None


def test_earlier_answer_in_a_thread_does_not_leak_into_a_refusal(engine, graph):
    engine(EngineResult(kind="text", text="31165"))
    run_question(graph, "How many users?", thread_id="t1")

    state = run_question(graph, "", thread_id="t1")

    assert state["reply_text"] == EMPTY_MESSAGE
    assert state["engine_result"] is None


def test_threads_are_kept_apart(engine, graph):
    engine(EngineResult(kind="text", text="31165"))
    run_question(graph, "How many users?", thread_id="t1")

    state = run_question(graph, "", thread_id="t2")

    assert state["reply_text"] == EMPTY_MESSAGE
    t1 = graph.get_state({"configurable": {"thread_id": "t1"}}).values
    assert t1["reply_text"] == "31165"


def test_checkpointed_state_is_plain_data_without_datasets(engine, graph):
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
    assert saved["engine_result"]["table"] == [{"country": "PT", "revenue_usd": 10.5}]


def test_graph_works_without_a_checkpointer(engine):
    engine(EngineResult(kind="text", text="ok"))
    graph = build_graph(DATASETS)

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
