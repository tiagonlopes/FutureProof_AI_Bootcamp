"""Graph nodes: thin wrappers that call into one subsystem each.

A node reads the state, calls its subsystem and returns the fields it
changes. Subsystem logic stays in interpreter/, engine/ and
output_validation/; nothing here talks to Slack or PandasAI directly.
"""

from __future__ import annotations

import logging
from dataclasses import asdict
from typing import Any, Callable, Mapping

from slack_talk_to_data.engine import EngineResult, ask
from slack_talk_to_data.interpreter import interpret
from slack_talk_to_data.interpreter.input_taker import Classify
from slack_talk_to_data.orchestration.state import QuestionState
from slack_talk_to_data.output_validation import validate

logger = logging.getLogger(__name__)

INTERPRET = "interpret"
REASON = "reason"
VALIDATE_OUTPUT = "validate_output"

Node = Callable[[QuestionState], dict[str, Any]]


def make_interpret_node(classify: Classify) -> Node:
    """Bind the LLM check to the Interpreter node."""

    def interpret_node(state: QuestionState) -> dict[str, Any]:
        decision = interpret(state.get("message", ""), classify)
        return {
            "question": decision.question,
            "tables": list(decision.tables),
            "wants_chart": decision.wants_chart,
            "refusal_category": decision.refusal_category,
            "refusal_reason": decision.refusal_reason,
            # Reset what an earlier question in the same thread left behind.
            "engine_result": None,
            "reply_text": "",
            "reply_chart_path": None,
        }

    return interpret_node


def route_after_interpret(state: QuestionState) -> str:
    """Refusals skip the Engine but still go through Output Validation."""
    return VALIDATE_OUTPUT if state.get("refusal_reason") else REASON


def make_reason_node(datasets_by_name: Mapping[str, Any]) -> Node:
    """Bind the datasets to the Engine node, so they never enter the state.

    The Engine gets only the tables the Interpreter selected.
    """

    def reason_node(state: QuestionState) -> dict[str, Any]:
        names = [n for n in state.get("tables") or [] if n in datasets_by_name]
        if not names:
            logger.warning("No tables selected; using all datasets")
            names = list(datasets_by_name)
        result = ask(
            state["question"],
            [datasets_by_name[n] for n in names],
            wants_chart=state.get("wants_chart", False),
        )
        return {"engine_result": asdict(result)}

    return reason_node


def validate_output_node(state: QuestionState) -> dict[str, Any]:
    raw = state.get("engine_result")
    reply = validate(EngineResult(**raw) if raw else None, state.get("refusal_reason"))
    return {"reply_text": reply.text, "reply_chart_path": reply.chart_path}
