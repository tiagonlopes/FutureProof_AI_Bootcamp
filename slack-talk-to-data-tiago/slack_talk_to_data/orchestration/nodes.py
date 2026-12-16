"""Graph nodes: thin wrappers that call into one subsystem each.

A node reads the state, calls its subsystem and returns the fields it
changes. Subsystem logic stays in interpreter/, engine/ and
output_validation/; nothing here talks to Slack or PandasAI directly.
"""

from __future__ import annotations

import logging
from dataclasses import asdict
from typing import Any, Callable, Mapping, Sequence

from langgraph.graph import END

from slack_talk_to_data.engine import EngineResult, ask
from slack_talk_to_data.interpreter import interpret
from slack_talk_to_data.interpreter.input_taker import Classify
from slack_talk_to_data.orchestration.state import QuestionState
from slack_talk_to_data.output_validation import OutputGuard, Retry, validate

logger = logging.getLogger(__name__)

INTERPRET = "interpret"
REASON = "reason"
VALIDATE_OUTPUT = "validate_output"

Node = Callable[[QuestionState], dict[str, Any]]


def make_interpret_node(classify: Classify, today: str | None = None) -> Node:
    """Bind the LLM check, and the date the data goes up to, to the
    Interpreter node."""

    def interpret_node(state: QuestionState) -> dict[str, Any]:
        decision = interpret(state.get("message", ""), classify, today)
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
            "attempts": 0,
            "verification": None,
            "retry": False,
            # last_truncated is kept: a "full data" follow-up needs it.
        }

    return interpret_node


def route_after_interpret(state: QuestionState) -> str:
    """Refusals skip the Engine but still go through Output Validation."""
    return VALIDATE_OUTPUT if state.get("refusal_reason") else REASON


def make_reason_node(
    datasets_by_name: Mapping[str, Any], today: str | None = None
) -> Node:
    """Bind the datasets to the Engine node, so they never enter the state.

    The Engine gets only the tables the Interpreter selected. today: the
    analysis date the Engine treats as today (None: the database's date).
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
            today=today,
        )
        return {"engine_result": asdict(result)}

    return reason_node


def make_validate_node(
    known_tables: Sequence[str],
    contact: str,
    guard: OutputGuard | None = None,
) -> Node:
    """Bind the known tables, the data contact and the output guard (which
    holds secret values) to the Output Validation node, outside the state."""
    known = list(known_tables)

    def validate_output_node(state: QuestionState) -> dict[str, Any]:
        raw = state.get("engine_result")
        attempts = state.get("attempts", 0)
        outcome = validate(
            EngineResult(**raw) if raw else None,
            question=state.get("question", ""),
            refusal_category=state.get("refusal_category"),
            refusal_reason=state.get("refusal_reason"),
            attempts=attempts,
            last_truncated=state.get("last_truncated"),
            known_tables=known,
            contact=contact,
            guard=guard,
        )

        if isinstance(outcome, Retry):
            logger.info(
                "Output check failed (%s) on attempt %d; retrying with all tables",
                outcome.reason,
                attempts + 1,
            )
            return {
                "attempts": attempts + 1,
                "verification": outcome.reason,
                "tables": known,
                "retry": True,
            }

        if outcome.failure:
            logger.info(
                "Output check failed (%s) on attempt %d; replying can't answer",
                outcome.failure,
                attempts + 1,
            )
        update: dict[str, Any] = {
            "reply_text": outcome.text,
            "reply_chart_path": outcome.chart_path,
            "verification": outcome.failure,
            "retry": False,
        }
        if not state.get("refusal_reason"):
            # An answered question replaces the thread's memory of a cut table.
            update["last_truncated"] = (
                {"sql": outcome.truncated_sql, "row_count": outcome.truncated_rows}
                if outcome.truncated_sql
                else None
            )
        return update

    return validate_output_node


def route_after_validate(state: QuestionState) -> str:
    """Back to the Engine once if the answer failed the check, else done."""
    return REASON if state.get("retry") else END
