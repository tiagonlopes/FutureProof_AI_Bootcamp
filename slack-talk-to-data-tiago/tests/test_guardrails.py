"""Tests for the fixed rules, against the labelled cases in evals/."""

from pathlib import Path

import pytest
import yaml

from slack_talk_to_data.interpreter.guardrails import (
    CHECK_FAILED,
    DATA_QUESTION,
    REFUSALS,
    check_rules,
)

CASES = yaml.safe_load(Path("evals/guardrail_cases.yaml").read_text(encoding="utf-8"))
RULE_CASES = [c for c in CASES if c.get("rule")]
DATA_QUESTIONS = [c for c in CASES if c["category"] == DATA_QUESTION]


def test_there_are_cases_of_every_kind():
    categories = {c["category"] for c in CASES}
    assert categories >= set(REFUSALS) - {"empty", "too_long", CHECK_FAILED}
    assert len(DATA_QUESTIONS) >= 20


@pytest.mark.parametrize("case", RULE_CASES, ids=lambda c: c["message"][:40])
def test_rules_catch_their_cases(case):
    assert check_rules(case["message"]) == case["category"]


@pytest.mark.parametrize("case", DATA_QUESTIONS, ids=lambda c: c["message"][:40])
def test_rules_never_block_a_data_question(case):
    assert check_rules(case["message"]) is None


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["message"][:40])
def test_a_rule_that_fires_gives_the_labelled_category(case):
    category = check_rules(case["message"])
    assert category in (None, case["category"])


def test_every_refusal_category_has_a_reply():
    for category, reply in REFUSALS.items():
        assert reply.strip(), category
    assert DATA_QUESTION not in REFUSALS
