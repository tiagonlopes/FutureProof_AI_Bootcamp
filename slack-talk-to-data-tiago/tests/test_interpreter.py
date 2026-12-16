"""Tests for the Interpreter (pass-through until step 3)."""

import pytest

from slack_talk_to_data.interpreter import interpret
from slack_talk_to_data.interpreter.input_taker import EMPTY_MESSAGE


def test_question_is_trimmed():
    assert interpret("  How many users?\n").question == "How many users?"
    assert interpret("How many users?").refusal_reason is None


@pytest.mark.parametrize("message", ["", "   ", None])
def test_empty_message_is_refused(message):
    assert interpret(message).refusal_reason == EMPTY_MESSAGE


@pytest.mark.parametrize(
    "message",
    [
        "<@U123ABC> How many users?",
        "<@U123ABC|analyst> How many users?",
        "How many <@U123ABC> users?",
    ],
)
def test_slack_mentions_are_removed(message):
    question = interpret(message).question
    assert "<@" not in question
    assert question.replace("  ", " ") in ("How many users?",)


def test_a_bare_mention_is_refused():
    assert interpret("<@U123ABC>").refusal_reason == EMPTY_MESSAGE
