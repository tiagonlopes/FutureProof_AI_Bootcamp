"""Input Taker: turns a Slack message into a checked question for the Engine.

Checks run in order and the first refusal wins:
empty -> too long -> fixed rules -> LLM check against the semantic layer.
The LLM check also picks the tables the Engine needs and says whether a
chart was asked for. A refused question never reaches the Engine, but its
reply still goes through Output Validation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Callable

from slack_talk_to_data.interpreter.classifier import Classification
from slack_talk_to_data.interpreter.guardrails import (
    DATA_QUESTION,
    EMPTY,
    FUTURE_PERIOD,
    MAX_QUESTION_LENGTH,
    REFUSALS,
    TOO_LONG,
    check_rules,
    future_period_reply,
)

EMPTY_MESSAGE = REFUSALS[EMPTY]

# Slack writes a mention as <@U123ABC> or <@U123ABC|name>.
_MENTION = re.compile(r"<@[A-Z0-9]+(?:\|[^>]*)?>")

Classify = Callable[[str], Classification]


@dataclass(frozen=True)
class InputDecision:
    """question: the cleaned question. tables: what the Engine needs.
    refusal_category / refusal_reason: set when it must not reach the Engine."""

    question: str
    tables: tuple[str, ...] = ()
    wants_chart: bool = False
    refusal_category: str | None = None
    refusal_reason: str | None = None


def interpret(
    message: str | None, classify: Classify, today: str | None = None
) -> InputDecision:
    """today: the date the data goes up to (ANALYSIS_DATE, YYYY-MM-DD); None
    uses the real date. A data question whose period starts after it is
    refused with future_period, and the reply names it."""
    question = " ".join(_MENTION.sub(" ", message or "").split())

    if not question:
        return _refuse("", EMPTY)
    if len(question) > MAX_QUESTION_LENGTH:
        return _refuse(question, TOO_LONG)

    rule = check_rules(question)
    if rule:
        return _refuse(question, rule)

    result = classify(question)
    if result.category != DATA_QUESTION:
        return _refuse(question, result.category)
    # The LLM reads the period's first day; the comparison with today is
    # plain code, so a past month is never refused by a misjudged date.
    current = today or date.today().isoformat()
    if result.period_start and result.period_start > current:
        return InputDecision(
            question=question,
            refusal_category=FUTURE_PERIOD,
            refusal_reason=future_period_reply(current),
        )
    return InputDecision(
        question=question, tables=result.tables, wants_chart=result.wants_chart
    )


def _refuse(question: str, category: str) -> InputDecision:
    return InputDecision(
        question=question,
        refusal_category=category,
        refusal_reason=REFUSALS[category],
    )
