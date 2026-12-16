"""Tests for the output GuardRails."""

import pytest

from slack_talk_to_data.output_validation.guardrails import (
    PERSONAL,
    SECRET,
    OutputGuard,
)

guard = OutputGuard(["db.example.test", "s3cr3t-password", "abc"])


@pytest.mark.parametrize(
    "column",
    [
        "email",
        "user_email",
        "phone_number",
        "first_name",
        "ip_address",
        "birth_date",
        "card_number",
        "credit_card_number",
        "street_address",
    ],
)
def test_personal_columns_are_blocked(column):
    assert guard.check(["ok"], ["user_id", column]) == PERSONAL


@pytest.mark.parametrize(
    "column",
    [
        "user_id",
        "country",
        "device_type",
        "plan",
        "amount_usd",
        "payment_method",
        "signup_date",
        "status",
        "credit_card_payments_2025",  # a count, not card numbers
    ],
)
def test_ordinary_columns_pass(column):
    assert guard.check(["ok"], [column]) is None


@pytest.mark.parametrize(
    "text",
    [
        "Contact jane.doe@example.com",
        "Call +351 912 345 678",
        "Card 4111 1111 1111 1111",
    ],
)
def test_personal_values_are_blocked(text):
    assert guard.check([text]) == PERSONAL


@pytest.mark.parametrize(
    "text",
    [
        "postgresql://reader:pw@host/db",
        "token xoxb-123-456-abc",
        "xapp-1-A0B-123",
        "key sk-abcdefghijklmnopqrstuvwx",
        "set DB_PASS first",
        "host is db.example.test",
        "s3cr3t-password",
    ],
)
def test_secrets_are_blocked(text):
    assert guard.check(["fine", text]) == SECRET


@pytest.mark.parametrize(
    "text",
    [
        "There are 31,165 users.",
        "Revenue was 151380.00 USD in 2024-01-01",
        "user 1234567890123 has 3 sessions",  # 13 digits, not Luhn-valid
        "abc",  # too short to be treated as a secret
        "89.35396518375242",  # decimals that happen to pass the card checksum
        "1234567890123.5",
    ],
)
def test_ordinary_answers_pass(text):
    assert guard.check([text]) is None


def test_empty_and_short_secret_values_are_ignored():
    assert OutputGuard(["", None, "5432"]).check(["port 5432"]) is None
