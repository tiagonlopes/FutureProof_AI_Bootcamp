"""Slack formatting: numbers, tables (capped at 20 rows), footer, length cap.

Formatting only changes how values look, never what they are. Text that came
from the data is escaped, so it cannot create Slack mentions or links.
"""

from __future__ import annotations

import re
from typing import Any, Sequence

MAX_ROWS = 20
MAX_TEXT = 3000

_MIDNIGHT = re.compile(r"^(\d{4}-\d{2}-\d{2})T00:00:00(?:\.0+)?Z?$")
_TIMESTAMP = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.\d+)?Z?$")


def escape(text: str) -> str:
    """Slack's three control characters."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def format_number(value: float) -> str:
    """31165 -> '31,165'; 1234.5678 -> '1,234.57'; 0.05234 -> '0.0523'."""
    if float(value).is_integer() and abs(value) < 1e15:
        return f"{int(value):,}"
    decimals = 2 if abs(value) >= 1 else 4
    return f"{value:,.{decimals}f}".rstrip("0").rstrip(".")


def format_number_text(text: str) -> str:
    try:
        return format_number(float(text))
    except (TypeError, ValueError):
        return escape(text)


def format_table(rows: list[dict[str, Any]], total_rows: int) -> tuple[str, bool]:
    """An aligned code block of at most MAX_ROWS rows; True if rows were cut."""
    if not rows:
        return "The data has no rows matching that question.", False

    shown = rows[:MAX_ROWS]
    columns = list(shown[0].keys())
    cells = [[_cell(row.get(c)) for c in columns] for row in shown]
    numeric = [
        all(_is_number(row.get(c)) for row in shown if row.get(c) is not None)
        for c in columns
    ]
    headers = [escape(str(c)) for c in columns]
    widths = [
        max(len(headers[i]), *(len(line[i]) for line in cells))
        for i in range(len(columns))
    ]

    def line(values: list[str]) -> str:
        return "  ".join(
            v.rjust(widths[i]) if numeric[i] else v.ljust(widths[i])
            for i, v in enumerate(values)
        ).rstrip()

    block = "```\n" + "\n".join([line(headers)] + [line(c) for c in cells]) + "\n```"
    truncated = total_rows > len(shown)
    if truncated:
        block += (
            f"\n_Showing {len(shown)} of {total_rows:,} rows: this table is not "
            'complete. Reply "full data" in this thread to get the SQL query and '
            "who to contact for the complete dataset._"
        )
    return block, truncated


# Active users are read from subscriptions on every plan; say so in the answer.
ACTIVE_USERS_NOTE = (
    "\n_Active users: everyone with a subscription active on that date, "
    "free plan included._"
)


def footer(tables: Sequence[str]) -> str:
    return f"\n_Source: {', '.join(tables)}_" if tables else ""


def cap_length(text: str) -> str:
    if len(text) <= MAX_TEXT:
        return text
    note = "\n_…answer cut to fit in Slack._"
    cut = text[: MAX_TEXT - len(note) - 4]
    newline = cut.rfind("\n")
    if newline > MAX_TEXT // 2:
        cut = cut[:newline]
    if cut.count("```") % 2 == 1:
        cut += "\n```"
    return cut + note


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if _is_number(value):
        return format_number(value)
    text = str(value)
    if match := _MIDNIGHT.match(text):
        return match.group(1)
    if match := _TIMESTAMP.match(text):
        return f"{match.group(1)} {match.group(2)}"
    return escape(text)
