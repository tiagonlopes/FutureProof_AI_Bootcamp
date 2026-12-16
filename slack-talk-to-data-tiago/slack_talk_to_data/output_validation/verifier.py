"""Output Verifier: turns an Engine result or a refusal into a Slack reply.

Pass-through for now: it shows text and charts as they are and replaces
Engine errors with a plain "can't answer" message. Step 5 adds the checks that
the answer is backed by the retrieved data, and the output GuardRails.
"""

from __future__ import annotations

from dataclasses import dataclass

from slack_talk_to_data.engine import EngineResult

CANNOT_ANSWER = "Sorry, I couldn't answer that from the company data."
CHART_CAPTION = "Here's the chart you asked for."


@dataclass(frozen=True)
class Reply:
    """What the Slack layer posts: text, a chart file, or both."""

    text: str = ""
    chart_path: str | None = None


def validate(result: EngineResult | None, refusal_reason: str | None = None) -> Reply:
    """Every reply, refusals included, comes through here before Slack."""
    if refusal_reason:
        return Reply(text=refusal_reason)
    if result is None or result.kind == "error":
        return Reply(text=CANNOT_ANSWER)
    if result.kind == "chart":
        return Reply(text=CHART_CAPTION, chart_path=result.chart_path)
    return Reply(text=result.text)
