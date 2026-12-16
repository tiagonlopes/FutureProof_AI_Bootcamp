"""Builds the LangGraph graph every question runs through.

    START -> interpret --> reason --> validate_output --> END
                 |           ^             |
                 |           +-- retry ----+  once, with all tables, when the
                 |                            first answer fails the check
                 +--> validate_output  (refusals and "full data" requests
                                        skip the Engine)

Setup in main.py builds it once at start-up. The Slack layer only calls
run_question.
"""

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from typing import Any, Mapping

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from slack_talk_to_data.orchestration.nodes import (
    INTERPRET,
    REASON,
    VALIDATE_OUTPUT,
    make_interpret_node,
    make_reason_node,
    make_validate_node,
    route_after_interpret,
    route_after_validate,
)
from slack_talk_to_data.interpreter.input_taker import Classify
from slack_talk_to_data.orchestration.state import QuestionState
from slack_talk_to_data.output_validation import OutputGuard, validate
from slack_talk_to_data.output_validation.reply import DEFAULT_CONTACT

logger = logging.getLogger(__name__)

# One lock per thread: two quick messages in the same Slack thread run one
# after the other instead of racing on the thread's checkpointed state.
_thread_locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)
_thread_locks_guard = threading.Lock()


def _lock_for(thread_id: str) -> threading.Lock:
    with _thread_locks_guard:
        return _thread_locks[thread_id]


def build_graph(
    datasets: Mapping[str, Any],
    classify: Classify,
    output_guard: OutputGuard | None = None,
    contact: str = DEFAULT_CONTACT,
    checkpointer: BaseCheckpointSaver | None = None,
    today: str | None = None,
) -> CompiledStateGraph:
    """datasets: {table name: dataset}. classify: the Interpreter's LLM check.
    output_guard: the output GuardRails (holds secret values, so it stays in
    a closure). contact: who to ask for full datasets. today: the analysis
    date (ANALYSIS_DATE) the Interpreter and Engine treat as today, or None."""
    graph = StateGraph(QuestionState)
    graph.add_node(INTERPRET, make_interpret_node(classify, today))
    graph.add_node(REASON, make_reason_node(datasets, today))
    graph.add_node(
        VALIDATE_OUTPUT, make_validate_node(list(datasets), contact, output_guard)
    )

    graph.add_edge(START, INTERPRET)
    graph.add_conditional_edges(
        INTERPRET, route_after_interpret, [REASON, VALIDATE_OUTPUT]
    )
    graph.add_edge(REASON, VALIDATE_OUTPUT)
    graph.add_conditional_edges(VALIDATE_OUTPUT, route_after_validate, [REASON, END])
    return graph.compile(checkpointer=checkpointer)


def run_question(
    graph: CompiledStateGraph, message: str, thread_id: str
) -> QuestionState:
    """Run one message through the graph and return the final state.

    thread_id keys the checkpointer: use the Slack thread, so follow-ups in a
    thread share history and different threads never mix.

    Never raises: if the graph fails unexpectedly, the reply is Output
    Validation's "can't answer" message, so every reply still comes from there.
    """
    with _lock_for(thread_id):
        try:
            return graph.invoke(
                {"message": message},
                config={"configurable": {"thread_id": thread_id}},
            )
        except Exception:
            logger.exception("Question graph failed")
            reply = validate(None)
            return {"reply_text": reply.text, "reply_chart_path": reply.chart_path}
