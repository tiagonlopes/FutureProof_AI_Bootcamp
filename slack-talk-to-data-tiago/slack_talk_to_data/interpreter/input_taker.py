"""Input Taker: turns a Slack message into a question for the Engine.

Pass-through for now: it only trims the text and refuses empty messages.
Step 3 adds chart detection and the input GuardRails (off-topic, unsafe and
data-changing requests).
"""

from __future__ import annotations

from dataclasses import dataclass

EMPTY_MESSAGE = "Please ask a question about the company data."


@dataclass(frozen=True)
class InputDecision:
    """question: the cleaned question. refusal_reason: set when it must not
    reach the Engine; the reply still goes through Output Validation."""

    question: str
    refusal_reason: str | None = None


def interpret(message: str) -> InputDecision:
    question = (message or "").strip()
    if not question:
        return InputDecision(question="", refusal_reason=EMPTY_MESSAGE)
    return InputDecision(question=question)
