"""The state one question carries through the LangGraph graph.

Rules (see AGENTS.md):
- Plain data only (str, bool, None, numbers, lists, dicts), so a checkpointer
  can save it. Custom classes go in as dicts (dataclasses.asdict).
- Never put datasets, connections or credentials here: checkpoints may be
  written to disk. The datasets reach the Engine node through build_graph.
- With a checkpointer, state persists per Slack thread, so the first node
  resets every per-question field.
"""

from __future__ import annotations

from typing import Any, TypedDict


class QuestionState(TypedDict, total=False):
    # Set by the Slack layer for each message.
    message: str
    # Interpreter
    question: str
    tables: list[str]  # table names the Engine needs (names only, never datasets)
    wants_chart: bool
    refusal_category: str | None
    refusal_reason: str | None
    # Engine: an EngineResult as a dict, or None when the Engine did not run.
    engine_result: dict[str, Any] | None
    # Output Validation: what the Slack layer posts.
    reply_text: str
    reply_chart_path: str | None
