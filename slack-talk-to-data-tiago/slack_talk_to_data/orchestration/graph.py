"""Builds the LangGraph graph every question runs through.

    START -> interpret -> reason -> validate_output -> END
    (a refused question goes from interpret straight to validate_output)

Setup in main.py builds it once at start-up. The Slack layer only calls
run_question.
"""

from __future__ import annotations

from typing import Any, Sequence

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from slack_talk_to_data.orchestration.nodes import (
    INTERPRET,
    REASON,
    VALIDATE_OUTPUT,
    interpret_node,
    make_reason_node,
    route_after_interpret,
    validate_output_node,
)
from slack_talk_to_data.orchestration.state import QuestionState


def build_graph(
    datasets: Sequence[Any],
    checkpointer: BaseCheckpointSaver | None = None,
) -> CompiledStateGraph:
    graph = StateGraph(QuestionState)
    graph.add_node(INTERPRET, interpret_node)
    graph.add_node(REASON, make_reason_node(datasets))
    graph.add_node(VALIDATE_OUTPUT, validate_output_node)

    graph.add_edge(START, INTERPRET)
    graph.add_conditional_edges(
        INTERPRET, route_after_interpret, [REASON, VALIDATE_OUTPUT]
    )
    graph.add_edge(REASON, VALIDATE_OUTPUT)
    graph.add_edge(VALIDATE_OUTPUT, END)
    return graph.compile(checkpointer=checkpointer)


def run_question(
    graph: CompiledStateGraph, message: str, thread_id: str
) -> QuestionState:
    """Run one message through the graph and return the final state.

    thread_id keys the checkpointer: use the Slack thread, so follow-ups in a
    thread share history and different threads never mix.
    """
    return graph.invoke(
        {"message": message}, config={"configurable": {"thread_id": thread_id}}
    )
