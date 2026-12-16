"""Tests for the Slack layer. Slack is faked: no network calls."""

import json
import logging
import os

import pytest
import slack_bolt.app.app as bolt_app
from slack_bolt.request import BoltRequest
from slack_sdk import WebClient
from slack_sdk.web.base_client import BaseClient
from slack_sdk.errors import SlackApiError
from slack_sdk.web import SlackResponse

from slack_talk_to_data.slack_app import app as slack_app


def _response(client, data):
    return SlackResponse(
        client=client,
        http_verb="POST",
        api_url="https://slack.test/api",
        req_args={},
        data=data,
        headers={},
        status_code=200,
    )


class FakeClient(WebClient):
    """Records Slack API calls instead of sending them."""

    def __init__(self, fail=(), calls=None, **_ignored):
        super().__init__(token="xoxb-test")
        self.calls = [] if calls is None else calls
        self.fail = set(fail)

    def _record(self, method, **kwargs):
        self.calls.append((method, kwargs))
        if method in self.fail:
            raise SlackApiError("refused", _response(self, {"ok": False}))
        return _response(self, {"ok": True, "ts": "999.000"})

    def auth_test(self, **kwargs):
        return _response(
            self, {"ok": True, "user_id": "UBOT", "bot_id": "BBOT", "team_id": "T1"}
        )

    def chat_postMessage(self, **kwargs):
        return self._record("chat_postMessage", **kwargs)

    def chat_update(self, **kwargs):
        return self._record("chat_update", **kwargs)

    def chat_delete(self, **kwargs):
        return self._record("chat_delete", **kwargs)

    def files_upload_v2(self, **kwargs):
        kwargs["file_existed"] = os.path.exists(kwargs["file"])
        return self._record("files_upload_v2", **kwargs)

    def methods(self):
        return [method for method, _ in self.calls]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Fail loudly if anything tries to reach the real Slack API."""

    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to call the real Slack API")

    monkeypatch.setattr(BaseClient, "_perform_urllib_http_request", refuse)


@pytest.fixture
def questions(monkeypatch):
    """Fake run_question: record calls and return the given reply."""
    calls = []

    def install(reply_text="31165", reply_chart_path=None):
        def fake_run_question(graph, message, thread_id):
            calls.append((message, thread_id))
            return {"reply_text": reply_text, "reply_chart_path": reply_chart_path}

        monkeypatch.setattr(slack_app, "run_question", fake_run_question)
        return calls

    return install


def dispatch(client, event, monkeypatch):
    """Send one Slack event through the real Bolt app, synchronously.

    Bolt builds a new WebClient for every request; make it a FakeClient that
    records into the test's client.
    """

    class SharedFakeClient(FakeClient):
        def __init__(self, **_ignored):
            super().__init__(fail=client.fail, calls=client.calls)

    monkeypatch.setattr(bolt_app, "WebClient", SharedFakeClient)
    app = slack_app.create_app(
        graph="graph",
        bot_token="xoxb-test",
        client=SharedFakeClient(),
        token_verification_enabled=False,
        process_before_response=True,
    )
    body = {
        "type": "event_callback",
        "team_id": "T1",
        "api_app_id": "A1",
        "event_id": "Ev1",
        "event_time": 1,
        "authorizations": [{"team_id": "T1", "user_id": "UBOT", "is_bot": True}],
        "event": event,
    }
    return app.dispatch(BoltRequest(body=json.dumps(body), mode="socket_mode"))


MENTION = {
    "type": "app_mention",
    "user": "U1",
    "channel": "C1",
    "ts": "100.000",
    "text": "<@UBOT> How many users?",
}


def test_mention_gets_placeholder_then_answer_in_the_thread(questions, monkeypatch):
    calls = questions(reply_text="31165")
    client = FakeClient()

    response = dispatch(client, MENTION, monkeypatch)

    assert response.status == 200
    assert calls == [("<@UBOT> How many users?", "C1:100.000")]
    assert client.calls == [
        (
            "chat_postMessage",
            {"channel": "C1", "thread_ts": "100.000", "text": slack_app.WORKING},
        ),
        ("chat_update", {"channel": "C1", "ts": "999.000", "text": "31165"}),
    ]


def test_message_already_in_a_thread_stays_in_that_thread(questions):
    calls = questions()
    client = FakeClient()

    slack_app.handle_event(
        {**MENTION, "ts": "105.000", "thread_ts": "100.000"}, client, "g"
    )

    assert calls[0][1] == "C1:100.000"
    assert client.calls[0][1]["thread_ts"] == "100.000"


def test_chart_is_uploaded_in_the_thread_and_deleted_locally(questions, tmp_path):
    chart = tmp_path / "chart.png"
    chart.write_bytes(b"png")
    questions(reply_text="Here's the chart you asked for.", reply_chart_path=str(chart))
    client = FakeClient()

    slack_app.handle_event(MENTION, client, "g")

    assert client.methods() == ["chat_postMessage", "files_upload_v2", "chat_delete"]
    upload = client.calls[1][1]
    assert upload["channel"] == "C1"
    assert upload["thread_ts"] == "100.000"
    assert upload["initial_comment"] == "Here's the chart you asked for."
    assert upload["file_existed"] is True
    assert client.calls[2][1] == {"channel": "C1", "ts": "999.000"}
    assert not chart.exists()


def test_failed_chart_upload_says_so_and_still_deletes_the_png(questions, tmp_path):
    chart = tmp_path / "chart.png"
    chart.write_bytes(b"png")
    questions(reply_text="caption", reply_chart_path=str(chart))
    client = FakeClient(fail={"files_upload_v2"})

    slack_app.handle_event(MENTION, client, "g")

    assert client.calls[-1] == (
        "chat_update",
        {"channel": "C1", "ts": "999.000", "text": slack_app.CHART_NOT_POSTED},
    )
    assert not chart.exists()


def test_direct_message_is_answered(questions, monkeypatch):
    calls = questions()
    client = FakeClient()
    dm = {
        "type": "message",
        "channel_type": "im",
        "user": "U1",
        "channel": "D1",
        "ts": "200.000",
        "text": "How many users?",
    }

    dispatch(client, dm, monkeypatch)

    assert calls == [("How many users?", "D1:200.000")]
    assert client.methods() == ["chat_postMessage", "chat_update"]


@pytest.mark.parametrize(
    "extra",
    [
        {"channel_type": "channel"},  # channel message without a mention
        {"channel_type": "im", "subtype": "message_changed"},  # an edit
        {"channel_type": "im", "bot_id": "B2"},  # another bot
    ],
)
def test_other_messages_are_ignored(questions, extra, monkeypatch):
    calls = questions()
    client = FakeClient()
    event = {
        "type": "message",
        "user": "U1",
        "channel": "D1",
        "ts": "1.0",
        "text": "hi",
    }

    dispatch(client, {**event, **extra}, monkeypatch)

    assert calls == []
    assert client.calls == []


@pytest.mark.parametrize("reaction", ["reaction_added", "reaction_removed"])
def test_reactions_are_ignored_quietly(questions, caplog, reaction, monkeypatch):
    calls = questions()
    client = FakeClient()
    event = {
        "type": reaction,
        "user": "U1",
        "reaction": "thumbsup",
        "item": {"type": "message", "channel": "C1", "ts": "100.000"},
    }

    with caplog.at_level(logging.WARNING):
        response = dispatch(client, event, monkeypatch)

    assert response.status == 200
    assert calls == []
    assert client.calls == []
    assert "Unhandled" not in caplog.text


def test_slack_errors_never_escape_and_the_answer_still_goes_out(questions):
    questions(reply_text="31165")
    client = FakeClient(fail={"chat_update"})

    slack_app.handle_event(MENTION, client, "g")

    assert client.calls[-1] == (
        "chat_postMessage",
        {"channel": "C1", "thread_ts": "100.000", "text": "31165"},
    )


def test_answer_is_posted_even_if_the_placeholder_failed(questions):
    questions(reply_text="31165")
    client = FakeClient(fail={"chat_postMessage"})

    slack_app.handle_event(MENTION, client, "g")  # must not raise

    assert client.methods() == ["chat_postMessage", "chat_postMessage"]
    assert client.calls[-1][1]["text"] == "31165"
