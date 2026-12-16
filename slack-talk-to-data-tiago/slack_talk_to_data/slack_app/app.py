"""The Slack layer: a Bolt app in Socket Mode.

It answers @mentions in channels and direct messages, always in the thread.
It only calls `run_question` on the graph: it never calls a subsystem or
PandasAI directly, and it posts only what Output Validation produced (plus a
short "working" status line). It passes the raw message text; cleaning it up
is the Input Taker's job.

Logs never contain question text or answers.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from langgraph.graph.state import CompiledStateGraph
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from slack_sdk import WebClient

from slack_talk_to_data.orchestration import run_question

logger = logging.getLogger(__name__)

# A status line while the graph runs, not an answer.
WORKING = "Looking into the data…"
# Shown only if Slack refuses the chart upload: a delivery problem, not an answer.
CHART_NOT_POSTED = "Sorry, I couldn't post the chart in Slack."


def create_app(graph: CompiledStateGraph, bot_token: str, **app_kwargs: Any) -> App:
    """Build the Bolt app. `app_kwargs` go to `App` (tests pass a fake client)."""
    app = App(token=bot_token, **app_kwargs)

    @app.event("app_mention")
    def on_mention(event: dict, client: WebClient) -> None:
        handle_event(event, client, graph)

    @app.event("message")
    def on_message(event: dict, client: WebClient) -> None:
        if is_direct_question(event):
            handle_event(event, client, graph)

    # The app subscribes to reaction events (see docs/slack_app_manifest.yaml).
    # Ignore them quietly; 👍/👎 answer feedback could go here later.
    @app.event("reaction_added")
    def on_reaction_added() -> None:
        pass

    @app.event("reaction_removed")
    def on_reaction_removed() -> None:
        pass

    return app


def is_direct_question(event: dict) -> bool:
    """A new message a person sent in a DM. Skips edits, joins and bots."""
    return (
        event.get("channel_type") == "im"
        and not event.get("subtype")
        and not event.get("bot_id")
    )


def handle_event(event: dict, client: WebClient, graph: CompiledStateGraph) -> None:
    """Answer one Slack message in its thread. Never raises."""
    channel = event["channel"]
    thread_ts = event.get("thread_ts") or event["ts"]
    started = time.perf_counter()

    placeholder_ts = _post(client, channel, thread_ts, WORKING)
    state = run_question(
        graph, event.get("text", ""), thread_id=f"{channel}:{thread_ts}"
    )
    text = state.get("reply_text") or ""
    chart_path = state.get("reply_chart_path")

    if chart_path:
        _post_chart(client, channel, thread_ts, placeholder_ts, text, chart_path)
    else:
        _replace(client, channel, thread_ts, placeholder_ts, text)

    logger.info(
        "Answered %s in %s (%s) in %.1fs",
        event.get("type"),
        channel,
        "chart" if chart_path else "text",
        time.perf_counter() - started,
    )


def start(app: App, app_token: str) -> None:
    """Connect to Slack over Socket Mode and block."""
    SocketModeHandler(app, app_token).start()


def _post(client: WebClient, channel: str, thread_ts: str, text: str) -> str | None:
    """Post in the thread and return the message ts, or None if Slack refused."""
    try:
        return client.chat_postMessage(channel=channel, thread_ts=thread_ts, text=text)[
            "ts"
        ]
    except Exception:
        logger.exception("Could not post a message in %s", channel)
        return None


def _replace(
    client: WebClient,
    channel: str,
    thread_ts: str,
    placeholder_ts: str | None,
    text: str,
) -> None:
    """Swap the placeholder for the reply, or post the reply if there is none."""
    if placeholder_ts:
        try:
            client.chat_update(channel=channel, ts=placeholder_ts, text=text)
            return
        except Exception:
            logger.exception("Could not update the placeholder in %s", channel)
    _post(client, channel, thread_ts, text)


def _post_chart(
    client: WebClient,
    channel: str,
    thread_ts: str,
    placeholder_ts: str | None,
    text: str,
    chart_path: str,
) -> None:
    """Upload the chart in the thread, drop the placeholder, delete the PNG."""
    try:
        client.files_upload_v2(
            channel=channel,
            thread_ts=thread_ts,
            file=chart_path,
            filename=Path(chart_path).name,
            initial_comment=text,
        )
    except Exception:
        logger.exception("Could not upload a chart in %s", channel)
        _replace(client, channel, thread_ts, placeholder_ts, CHART_NOT_POSTED)
        return
    finally:
        # Charts are data: don't keep them on disk once they are in Slack.
        Path(chart_path).unlink(missing_ok=True)

    if placeholder_ts:
        try:
            client.chat_delete(channel=channel, ts=placeholder_ts)
        except Exception:
            logger.exception("Could not delete the placeholder in %s", channel)
