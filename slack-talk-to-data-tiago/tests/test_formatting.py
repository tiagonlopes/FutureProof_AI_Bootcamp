"""Tests for Slack formatting."""

import pytest

from slack_talk_to_data.output_validation.formatting import (
    MAX_ROWS,
    MAX_TEXT,
    cap_length,
    escape,
    footer,
    format_number,
    format_number_text,
    format_table,
)


@pytest.mark.parametrize(
    "value, shown",
    [
        (31165, "31,165"),
        (31165.0, "31,165"),
        (1234.5678, "1,234.57"),
        (151380.5, "151,380.5"),
        (0.05234, "0.0523"),
        (-15, "-15"),
    ],
)
def test_format_number(value, shown):
    assert format_number(value) == shown


def test_number_text_falls_back_to_escaped_text():
    assert format_number_text("31165") == "31,165"
    assert format_number_text("n/a <b>") == "n/a &lt;b&gt;"


def test_escape_stops_mentions_and_links():
    assert escape("<!channel> & <@U1>") == "&lt;!channel&gt; &amp; &lt;@U1&gt;"


def test_table_is_an_aligned_code_block():
    rows = [
        {"country": "US", "revenue_usd": 151380.0, "month": "2024-01-01T00:00:00.000"},
        {
            "country": "India",
            "revenue_usd": 70560.5,
            "month": "2024-02-01T10:30:00.000",
        },
    ]

    text, truncated = format_table(rows, total_rows=2)

    assert not truncated
    assert text == (
        "```\n"
        "country  revenue_usd  month\n"
        "US           151,380  2024-01-01\n"
        "India       70,560.5  2024-02-01 10:30:00\n"
        "```"
    )


def test_table_is_cut_to_20_rows_with_the_note():
    rows = [{"day": f"2025-01-{i:02d}", "sessions": i} for i in range(1, 31)]

    text, truncated = format_table(rows, total_rows=365)

    assert truncated
    assert text.count("\n2025-01-") == MAX_ROWS
    assert text.endswith(
        '_Showing 20 of 365 rows: this table is not complete. Reply "full data" '
        "in this thread to get the SQL query and who to contact for the complete "
        "dataset._"
    )


def test_empty_table_says_so():
    assert format_table([], 0) == (
        "The data has no rows matching that question.",
        False,
    )


def test_footer_lists_the_tables():
    assert footer(["payments", "subscriptions", "users"]) == (
        "\n_Source: payments, subscriptions, users_"
    )
    assert footer([]) == ""


def test_long_text_is_cut_and_code_blocks_closed():
    text = "```\n" + "\n".join("row %d" % i for i in range(2000)) + "\n```"

    cut = cap_length(text)

    assert len(cut) <= MAX_TEXT
    assert cut.count("```") % 2 == 0
    assert cut.endswith("_…answer cut to fit in Slack._")
    assert cap_length("short") == "short"
