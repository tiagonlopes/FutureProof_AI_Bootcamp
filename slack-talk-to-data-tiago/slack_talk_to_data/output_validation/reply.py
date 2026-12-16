"""validate(): turns an Engine result or a refusal into the Slack reply.

Every reply, refusals included, comes through here. For an answer it runs the
Output Verifier, then the output GuardRails, then Slack formatting. When the
check fails on the first attempt it asks the graph to retry once with all
tables (Retry); on the second failure it gives the "can't answer" reply.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Sequence

from slack_talk_to_data.engine import EngineResult
from slack_talk_to_data.interpreter.guardrails import BULK_EXPORT, FULL_DATA_REQUEST
from slack_talk_to_data.output_validation.formatting import (
    ACTIVE_USERS_NOTE,
    cap_length,
    escape,
    footer,
    format_number_text,
    format_table,
)
from slack_talk_to_data.output_validation.guardrails import PERSONAL, OutputGuard
from slack_talk_to_data.output_validation.verifier import queried_tables, verify

CANNOT_ANSWER = "Sorry, I couldn't answer that from the company data."
CHART_CAPTION = "Here's the chart you asked for."
PERSONAL_BLOCKED = (
    "I can't share that answer because it would include personal information."
)
DEFAULT_CONTACT = "the data team"

_NO_GUARD = OutputGuard()

# "active users" written out. The acronyms DAU, WAU and MAU are session
# counts, so they never match.
_ACTIVE_USERS = re.compile(r"\bactive\s+users?\b", re.IGNORECASE)


@dataclass(frozen=True)
class Reply:
    """What the Slack layer posts.

    truncated_sql / truncated_rows: set when a table was cut to 20 rows, so a
    later "full data" request in the thread can get the query.
    failure: why the answer was replaced by CANNOT_ANSWER (for logs).
    """

    text: str = ""
    chart_path: str | None = None
    truncated_sql: str | None = None
    truncated_rows: int | None = None
    failure: str | None = None


@dataclass(frozen=True)
class Retry:
    """The answer failed the check on the first attempt: run the Engine again."""

    reason: str


def validate(
    result: EngineResult | None,
    *,
    question: str = "",
    refusal_category: str | None = None,
    refusal_reason: str | None = None,
    attempts: int = 0,
    last_truncated: dict[str, Any] | None = None,
    known_tables: Sequence[str] = (),
    contact: str = DEFAULT_CONTACT,
    guard: OutputGuard | None = None,
) -> Reply | Retry:
    if refusal_category == FULL_DATA_REQUEST:
        return Reply(text=_full_data_reply(last_truncated, contact))
    if refusal_category == BULK_EXPORT and refusal_reason:
        return Reply(
            text=f"{refusal_reason} For full datasets, please contact {contact}."
        )
    if refusal_reason:
        return Reply(text=refusal_reason)
    if result is None:
        return Reply(text=CANNOT_ANSWER, failure="no_result")

    failure = verify(result, question, known_tables)
    if failure:
        if attempts == 0:
            return Retry(failure)
        return Reply(text=CANNOT_ANSWER, failure=failure)

    blocked = (guard or _NO_GUARD).check(
        _texts(result), [c for q in result.queries for c in q.get("columns", [])]
    )
    if blocked == PERSONAL:
        return Reply(text=PERSONAL_BLOCKED, failure="personal_data_in_answer")
    if blocked:
        return Reply(text=CANNOT_ANSWER, failure="secret_in_answer")

    tables = queried_tables(result, known_tables)
    source = _active_users_note(question, tables) + footer(tables)
    if result.kind == "chart":
        return Reply(text=CHART_CAPTION + source, chart_path=result.chart_path)
    if result.value_type == "dataframe":
        block, truncated = format_table(
            result.table or [], result.table_row_count or len(result.table or [])
        )
        last_sql = result.queries[-1]["sql"] if truncated and result.queries else None
        return Reply(
            text=cap_length(block + source),
            truncated_sql=last_sql,
            truncated_rows=result.table_row_count if last_sql else None,
        )
    if result.value_type == "number":
        return Reply(text=format_number_text(result.text) + source)
    return Reply(text=cap_length(escape(result.text) + source))


def _active_users_note(question: str, tables: Sequence[str]) -> str:
    """The free-plan note, for an "active users" answer read from subscriptions."""
    if "subscriptions" in tables and _ACTIVE_USERS.search(question or ""):
        return ACTIVE_USERS_NOTE
    return ""


def _full_data_reply(last_truncated: dict[str, Any] | None, contact: str) -> str:
    if last_truncated and last_truncated.get("sql"):
        rows = last_truncated.get("row_count")
        size = f" ({rows:,} rows)" if isinstance(rows, int) else ""
        return (
            f"Here is the query behind that table{size}:\n"
            f"```\n{escape(last_truncated['sql'].strip())}\n```\n"
            f"For the complete dataset, please contact {contact}."
        )
    return (
        "There's no cut-off table in this thread to complete. "
        f"For full datasets, please contact {contact}."
    )


def _texts(result: EngineResult) -> list[str]:
    texts = [result.text or ""]
    for row in result.table or []:
        texts.extend(str(v) for v in row.values() if v is not None)
    return texts
