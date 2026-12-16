"""Input Taker: turns a Slack message into a question for the Engine.

For now it removes Slack mention tokens, trims the text and refuses empty
messages. Step 4 adds chart detection and the input GuardRails (off-topic,
unsafe and data-changing requests).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

EMPTY_MESSAGE = "Please ask a question about the company data."

# Slack writes a mention as <@U123ABC> or <@U123ABC|name>.
_MENTION = re.compile(r"<@[A-Z0-9]+(?:\|[^>]*)?>")


@dataclass(frozen=True)
class InputDecision:
    """question: the cleaned question. refusal_reason: set when it must not
    reach the Engine; the reply still goes through Output Validation."""

    question: str
    refusal_reason: str | None = None


def interpret(message: str | None) -> InputDecision:
    question = " ".join(_MENTION.sub(" ", message or "").split())
    if not question:
        return InputDecision(question="", refusal_reason=EMPTY_MESSAGE)
    return InputDecision(question=question)
