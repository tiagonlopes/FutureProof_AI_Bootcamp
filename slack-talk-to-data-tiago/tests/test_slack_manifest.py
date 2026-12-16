"""The Slack app manifest keeps every setting the code relies on."""

from pathlib import Path

import yaml

MANIFEST = yaml.safe_load(
    Path("docs/slack_app_manifest.yaml").read_text(encoding="utf-8")
)


def test_socket_mode_is_on():
    assert MANIFEST["settings"]["socket_mode_enabled"] is True


def test_events_the_code_listens_to_are_subscribed():
    events = MANIFEST["settings"]["event_subscriptions"]["bot_events"]
    assert {"app_mention", "message.im"} <= set(events)


def test_scopes_the_code_uses_are_granted():
    scopes = MANIFEST["oauth_config"]["scopes"]["bot"]
    assert {"app_mentions:read", "im:history", "chat:write", "files:write"} <= set(
        scopes
    )


def test_people_can_dm_the_bot():
    app_home = MANIFEST["features"]["app_home"]
    assert app_home["messages_tab_enabled"] is True
    assert app_home["messages_tab_read_only_enabled"] is False
