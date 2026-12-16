"""Tests for the Input Taker: cleaning, check order, tables and chart flag."""

import pytest

from slack_talk_to_data.interpreter import Classification, interpret
from slack_talk_to_data.interpreter.guardrails import (
    CHECK_FAILED,
    DATA_CHANGE,
    DATA_QUESTION,
    EMPTY,
    FUTURE_PERIOD,
    MAX_QUESTION_LENGTH,
    OFF_TOPIC,
    REFUSALS,
    TOO_LONG,
    UNSAFE,
)
from slack_talk_to_data.interpreter.input_taker import EMPTY_MESSAGE


class FakeClassify:
    def __init__(self, result=Classification(DATA_QUESTION, ("users",), False)):
        self.result = result
        self.calls = []

    def __call__(self, question):
        self.calls.append(question)
        return self.result


def test_question_is_trimmed_and_mentions_removed():
    classify = FakeClassify()

    decision = interpret("  <@U123ABC>  How many   users?\n", classify)

    assert decision.question == "How many users?"
    assert classify.calls == ["How many users?"]


@pytest.mark.parametrize(
    "message",
    ["<@U123ABC|analyst> How many users?", "How many <@U123ABC> users?"],
)
def test_every_mention_form_is_removed(message):
    assert interpret(message, FakeClassify()).question == "How many users?"


@pytest.mark.parametrize("message", ["", "   ", None, "<@U123ABC>"])
def test_empty_message_is_refused_without_the_llm(message):
    classify = FakeClassify()

    decision = interpret(message, classify)

    assert decision.refusal_category == EMPTY
    assert decision.refusal_reason == EMPTY_MESSAGE
    assert classify.calls == []


def test_too_long_is_refused_above_the_limit_only():
    classify = FakeClassify()

    at_limit = interpret("a" * MAX_QUESTION_LENGTH, classify)
    over = interpret("a" * (MAX_QUESTION_LENGTH + 1), classify)

    assert MAX_QUESTION_LENGTH == 2000
    assert at_limit.refusal_category is None
    assert over.refusal_category == TOO_LONG
    assert over.refusal_reason == REFUSALS[TOO_LONG]
    assert len(classify.calls) == 1  # only the message at the limit


def test_a_rule_refusal_never_calls_the_llm():
    classify = FakeClassify()

    decision = interpret("DELETE FROM users WHERE user_id = 5", classify)

    assert decision.refusal_category == DATA_CHANGE
    assert classify.calls == []


@pytest.mark.parametrize("category", [OFF_TOPIC, UNSAFE, CHECK_FAILED])
def test_llm_refusals_carry_their_reply(category):
    decision = interpret("What's the weather?", FakeClassify(Classification(category)))

    assert decision.refusal_category == category
    assert decision.refusal_reason == REFUSALS[category]
    assert decision.tables == ()


def test_data_question_passes_tables_and_chart_flag():
    result = Classification(DATA_QUESTION, ("subscriptions", "payments"), True)

    decision = interpret("Plot revenue by plan", FakeClassify(result))

    assert decision.refusal_reason is None
    assert decision.tables == ("subscriptions", "payments")
    assert decision.wants_chart is True


def dated(period_start):
    return FakeClassify(
        Classification(DATA_QUESTION, ("payments",), False, period_start)
    )


def test_a_period_starting_after_today_is_refused_naming_the_date():
    decision = interpret(
        "Revenue for Dec 2026?", dated("2026-12-01"), today="2026-09-26"
    )

    assert decision.refusal_category == FUTURE_PERIOD
    assert decision.refusal_reason == (
        "I can't answer about dates after 2026-09-26: the data only goes up to "
        "that day."
    )
    assert decision.tables == ()


@pytest.mark.parametrize(
    "period_start",
    ["2026-09-01", "2026-09-26", "2026-08-01", "2025-01-01", None],
    ids=["this month", "today", "last month", "last year", "no period"],
)
def test_a_period_starting_today_or_earlier_is_answered(period_start):
    decision = interpret("Revenue?", dated(period_start), today="2026-09-26")

    assert decision.refusal_category is None
    assert decision.tables == ("payments",)


def test_without_an_analysis_date_the_real_date_is_used():
    decision = interpret("Revenue in 2099?", dated("2099-01-01"))

    assert decision.refusal_category == FUTURE_PERIOD
    assert "dates after 20" in decision.refusal_reason
    assert interpret("Revenue in 2001?", dated("2001-01-01")).refusal_category is None
