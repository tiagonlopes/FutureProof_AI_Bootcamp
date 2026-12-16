"""PandasAI v3 Reasoner: turns a question into an answer from the database.

The Engine only reasons. It does not configure PandasAI (Setup does that at
start-up), does not judge whether an answer may be shared (Output Validation
does that), never talks to Slack and does not import LangGraph: the
orchestration graph calls `ask` from one of its nodes.

It also records what it retrieved: every query PandasAI ran and the numbers
those queries returned (the evidence Output Validation checks answers
against).
"""

from __future__ import annotations

import json
import math
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Sequence

import pandas as pd
import pandasai as pai
from pandasai.core.response import (
    ChartResponse,
    DataFrameResponse,
    ErrorResponse,
)
from pandasai.dataframe.base import DataFrame

# Same folder PandasAI uses for its own charts. Relative to the project root.
CHART_DIR = Path("exports", "charts")

# Keep state and checkpoints small: Slack shows at most 20 rows anyway.
MAX_TABLE_ROWS = 100
MAX_EVIDENCE = 20_000

# matplotlib's pyplot keeps one "current figure" per process, so two charts
# drawn at the same time on Slack worker threads could mix. Draw one at a time.
_CHART_LOCK = threading.Lock()


@dataclass(frozen=True)
class EngineResult:
    """What the Engine hands to Output Validation.

    Every field holds plain data (str, numbers, None, lists and dicts), so the
    result can live in LangGraph state and be checkpointed.

    kind:            "text", "chart" or "error".
    text:            the answer as plain text ("" for charts and errors).
    table:           for table answers, the first MAX_TABLE_ROWS rows as dicts.
    table_row_count: for table answers, the total number of rows.
    chart_path:      the PNG file, for charts.
    value_type:      the PandasAI response type: number, string, dataframe, chart or error.
    code:            the code PandasAI ran (it contains the SQL).
    queries:         every successful query: {"sql", "columns", "row_count"}.
    evidence:        distinct numbers the queries returned, plus their row counts.
    error:           what went wrong, for errors. Not meant for end users.
    """

    kind: Literal["text", "chart", "error"]
    text: str = ""
    table: list[dict[str, Any]] | None = None
    table_row_count: int | None = None
    chart_path: str | None = None
    value_type: str | None = None
    code: str | None = None
    queries: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[float] = field(default_factory=list)
    error: str | None = None


class _RecordingAgent(pai.Agent):
    """A PandasAI Agent that records every query its generated code runs.

    Overrides PandasAI's internal `_execute_sql_query` (PandasAI is locked at
    3.0.0; tests/test_engine.py checks the method is still there).
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._start_recording()

    def _start_recording(self) -> None:
        self.recorded_queries: list[dict[str, Any]] = []
        self.recorded_evidence: set[float] = set()

    def _execute_sql_query(self, query: str) -> pd.DataFrame:
        df = super()._execute_sql_query(query)
        self.recorded_queries.append(
            {
                "sql": query,
                "columns": [str(c) for c in df.columns],
                "row_count": int(len(df)),
            }
        )
        _collect_numbers(df, self.recorded_evidence)
        self.recorded_evidence.add(float(len(df)))
        return df


def ask(
    question: str,
    datasets: Sequence[DataFrame],
    wants_chart: bool = False,
    today: str | None = None,
) -> EngineResult:
    """Ask PandasAI one question over the given datasets.

    The caller passes only the tables the question needs. With wants_chart,
    PandasAI must return a chart (it retries if its code returns another type).
    today: the analysis date ("2026-09-26") to treat as today, or None to let
    the database's own date stand.
    """
    if not question or not question.strip():
        return EngineResult(kind="error", error="Empty question.")

    prompt = with_today(question, today)
    try:
        agent = _RecordingAgent(list(datasets))
        if wants_chart:
            with _CHART_LOCK:
                response = agent.chat(prompt, output_type="plot")
        else:
            response = agent.chat(prompt)
    except Exception as exc:  # PandasAI, LLM or database failure
        return EngineResult(kind="error", error=f"{type(exc).__name__}: {exc}")

    return _to_result(
        response,
        queries=list(agent.recorded_queries),
        evidence=sorted(agent.recorded_evidence),
    )


# How relative periods are read, so "last year" means the same thing to the
# bot as to the people asking.
CALENDAR_PERIODS = (
    "'Last year' means the previous calendar year, 'last month' the previous "
    "calendar month and 'last quarter' the previous calendar quarter; 'the "
    "last 12 months' or 'the past 30 days' are rolling windows ending today."
)


def with_today(question: str, today: str | None) -> str:
    """Put the analysis date and the meaning of relative periods in front of
    the question, so "today", "current" and "last year" use them instead of
    CURRENT_DATE. Without a date, only the meaning of the periods is added."""
    lines = []
    if today:
        lines.append(
            f"Today is {today}. Use this date for 'today', 'now', 'current' and "
            "periods counted back from now; never use CURRENT_DATE, NOW() or the "
            "system date."
        )
    lines.append(CALENDAR_PERIODS)
    return " ".join(lines) + f"\n\nQuestion: {question}"


def _collect_numbers(df: pd.DataFrame, evidence: set[float]) -> None:
    """Add the distinct finite numbers in `df` to `evidence`, up to the cap."""
    for column in df.columns:
        if len(evidence) >= MAX_EVIDENCE:
            return
        series = df[column]
        if pd.api.types.is_bool_dtype(series) or pd.api.types.is_datetime64_any_dtype(
            series
        ):
            continue
        if not pd.api.types.is_numeric_dtype(series):
            # Postgres NUMERIC arrives as Decimal objects; numeric text counts too.
            series = pd.to_numeric(series, errors="coerce")
        for value in pd.unique(series.dropna()):
            number = float(value)
            if math.isfinite(number):
                evidence.add(number)
                if len(evidence) >= MAX_EVIDENCE:
                    return


def _to_result(
    response: Any,
    queries: list[dict[str, Any]] | None = None,
    evidence: list[float] | None = None,
) -> EngineResult:
    common = {
        "value_type": getattr(response, "type", None),
        "code": getattr(response, "last_code_executed", None),
        "queries": queries or [],
        "evidence": evidence or [],
    }

    if isinstance(response, ErrorResponse):
        return EngineResult(
            kind="error", error=response.error or str(response.value), **common
        )

    if isinstance(response, ChartResponse):
        return EngineResult(kind="chart", chart_path=_chart_file(response), **common)

    if isinstance(response, DataFrameResponse):
        df = response.value
        head = df.head(MAX_TABLE_ROWS)
        return EngineResult(
            kind="text",
            text=head.to_string(index=False),
            # Through JSON so numpy, Decimal and timestamps become plain values.
            table=json.loads(head.to_json(orient="records", date_format="iso")),
            table_row_count=int(len(df)),
            **common,
        )

    return EngineResult(kind="text", text=str(response.value), **common)


def _chart_file(response: ChartResponse) -> str:
    """Return a PNG path for the chart, saving it first if it came as base64."""
    if not str(response.value).startswith("data:image"):
        return str(response.value)

    CHART_DIR.mkdir(parents=True, exist_ok=True)
    path = CHART_DIR / f"chart_{uuid.uuid4().hex}.png"
    response.save(str(path))
    return str(path)
