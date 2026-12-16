"""Graph nodes: thin wrappers that call into one subsystem each.

A node reads the state, calls its subsystem and returns the fields it
changes. Subsystem logic stays in interpreter/, engine/ and
output_validation/; nothing here talks to Slack or PandasAI directly.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Callable, Sequence

from slack_talk_to_data.engine import EngineResult, ask
from slack_talk_to_data.interpreter import interpret
from slack_talk_to_data.orchestration.state import QuestionState
from slack_talk_to_data.output_validation import validate

INTERPRET = "interpret"
REASON = "reason"
VALIDATE_OUTPUT = "validate_output"


def interpret_node(state: QuestionState) -> dict[str, Any]:
    decision = interpret(state.get("message", ""))
    return {
        "question": decision.question,
        "refusal_reason": decision.refusal_reason,
        # Reset what an earlier question in the same thread left behind.
        "engine_result": None,
        "reply_text": "",
        "reply_chart_path": None,
    }


def route_after_interpret(state: QuestionState) -> str:
    """Refusals skip the Engine but still go through Output Validation."""
    return VALIDATE_OUTPUT if state.get("refusal_reason") else REASON


def make_reason_node(
    datasets: Sequence[Any],
) -> Callable[[QuestionState], dict[str, Any]]:
    """Bind the datasets to the Engine node, so they never enter the state."""

    def reason_node(state: QuestionState) -> dict[str, Any]:
        return {"engine_result": asdict(ask(state["question"], datasets))}

    return reason_node


def validate_output_node(state: QuestionState) -> dict[str, Any]:
    raw = state.get("engine_result")
    reply = validate(EngineResult(**raw) if raw else None, state.get("refusal_reason"))
    return {"reply_text": reply.text, "reply_chart_path": reply.chart_path}
