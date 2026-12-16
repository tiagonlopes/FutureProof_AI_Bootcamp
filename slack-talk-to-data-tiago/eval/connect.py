"""The one place the eval touches your bot.

run_eval.py calls ask_bot() once per question and checks what it returns.

Each question runs through the bot's real LangGraph graph (Interpreter ->
Engine -> Output Validation), the same path a Slack message takes, but
without Slack: Setup builds the graph once and run_question answers.
"""

import logging
import os
import uuid
from pathlib import Path

from slack_talk_to_data.main import setup
from slack_talk_to_data.orchestration import run_question

PROJECT_ROOT = Path(__file__).resolve().parent.parent

_graph = None


def _get_graph():
    """Run Setup once, on the first question, and reuse the graph after that."""
    global _graph
    if _graph is None:
        # Setup reads datasets/ relative to the project root.
        os.chdir(PROJECT_ROOT)
        # PandasAI logs questions, prompts and sample rows at INFO.
        logging.getLogger("pandasai").setLevel(logging.WARNING)
        _graph = setup()
    return _graph


def ask_bot(question: str) -> str:
    # A new thread per question, so no question sees an earlier one's history.
    thread_id = f"eval:{uuid.uuid4()}"
    state = run_question(_get_graph(), question, thread_id)
    chart = state.get("reply_chart_path")
    if chart:
        Path(chart).unlink(missing_ok=True)  # charts are data: don't keep them
    return state.get("reply_text") or ""
