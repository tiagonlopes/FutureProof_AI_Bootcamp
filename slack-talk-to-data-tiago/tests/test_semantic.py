"""Tests for the semantic summary and the join-path rule."""

import pytest

from slack_talk_to_data import main
from slack_talk_to_data.interpreter.semantic import (
    add_join_tables,
    build_semantic_summary,
)

ORDER = ["users", "sessions", "subscriptions", "trials", "payments"]


@pytest.fixture
def datasets(monkeypatch):
    for name, value in {
        "DB_HOST": "db.example.test",
        "DB_PORT": "5432",
        "DB_NAME": "testdb",
        "DB_USER": "reader",
        "DB_PASS": "hunter2-secret",
    }.items():
        monkeypatch.setenv(name, value)
    return main.load_datasets()


def test_summary_lists_every_table_with_columns_and_join_notes(datasets):
    summary = build_semantic_summary(datasets)

    for name in ORDER:
        assert f"## Table: {name}" in summary
    assert "- amount_usd (float):" in summary
    assert "join through subscriptions" in summary


def test_summary_never_contains_connection_details(datasets):
    summary = build_semantic_summary(datasets)

    for value in ["db.example.test", "hunter2-secret", "reader", "testdb", "5432"]:
        assert value not in summary


def test_join_rule_matches_the_payments_description(datasets):
    payments = next(df for df in datasets if df.schema.name == "payments")
    assert "payments has no user_id" in payments.schema.description
    assert "join through subscriptions" in payments.schema.description


@pytest.mark.parametrize(
    "selected, expected",
    [
        (["payments", "users"], ["users", "subscriptions", "payments"]),
        (["payments", "sessions"], ["sessions", "subscriptions", "payments"]),
        (["payments", "trials"], ["subscriptions", "trials", "payments"]),
        (["payments"], ["payments"]),
        (["payments", "subscriptions"], ["subscriptions", "payments"]),
        (["users", "sessions"], ["users", "sessions"]),
        (["trials", "users"], ["users", "trials"]),
        ([], []),
    ],
)
def test_add_join_tables(selected, expected):
    assert add_join_tables(selected, ORDER) == expected
