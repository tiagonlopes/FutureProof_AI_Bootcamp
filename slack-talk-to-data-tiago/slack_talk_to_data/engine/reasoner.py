"""PandasAI v3 Reasoner: turns a question into an answer from the database.

The Engine only reasons. It does not configure PandasAI (Setup does that at
start-up), does not judge whether an answer may be shared (Output Validation
does that), never talks to Slack and does not import LangGraph: the
orchestration graph calls `ask` from one of its nodes.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Sequence

import pandasai as pai
from pandasai.core.response import (
    ChartResponse,
    DataFrameResponse,
    ErrorResponse,
)
from pandasai.dataframe.base import DataFrame

# Same folder PandasAI uses for its own charts. Relative to the project root.
CHART_DIR = Path("exports", "charts")


@dataclass(frozen=True)
class EngineResult:
    """What the Engine hands to Output Validation.

    Every field holds plain data (str, None, list of dicts of plain values),
    so the result can live in LangGraph state and be checkpointed.

    kind:       "text", "chart" or "error".
    text:       the answer as plain text ("" for charts and errors).
    table:      for table answers, the rows as a list of dicts.
    chart_path: the PNG file, for charts.
    value_type: the PandasAI response type: number, string, dataframe, chart or error.
    code:       the code PandasAI ran (it contains the SQL), for verification.
    error:      what went wrong, for errors. Not meant for end users.
    """

    kind: Literal["text", "chart", "error"]
    text: str = ""
    table: list[dict[str, Any]] | None = None
    chart_path: str | None = None
    value_type: str | None = None
    code: str | None = None
    error: str | None = None


def ask(
    question: str, datasets: Sequence[DataFrame], wants_chart: bool = False
) -> EngineResult:
    """Ask PandasAI one question over the given datasets.

    The caller passes only the tables the question needs. With wants_chart,
    PandasAI must return a chart (it retries if its code returns another type).
    """
    if not question or not question.strip():
        return EngineResult(kind="error", error="Empty question.")

    try:
        agent = pai.Agent(list(datasets))
        response = agent.chat(question, output_type="plot" if wants_chart else None)
    except Exception as exc:  # PandasAI, LLM or database failure
        return EngineResult(kind="error", error=f"{type(exc).__name__}: {exc}")

    return _to_result(response)


def _to_result(response: Any) -> EngineResult:
    code = getattr(response, "last_code_executed", None)
    value_type = getattr(response, "type", None)

    if isinstance(response, ErrorResponse):
        return EngineResult(
            kind="error",
            value_type=value_type,
            code=code,
            error=response.error or str(response.value),
        )

    if isinstance(response, ChartResponse):
        return EngineResult(
            kind="chart",
            chart_path=_chart_file(response),
            value_type=value_type,
            code=code,
        )

    if isinstance(response, DataFrameResponse):
        df = response.value
        return EngineResult(
            kind="text",
            text=df.to_string(index=False),
            # Through JSON so numpy, Decimal and timestamps become plain values.
            table=json.loads(df.to_json(orient="records", date_format="iso")),
            value_type=value_type,
            code=code,
        )

    return EngineResult(
        kind="text", text=str(response.value), value_type=value_type, code=code
    )


def _chart_file(response: ChartResponse) -> str:
    """Return a PNG path for the chart, saving it first if it came as base64."""
    if not str(response.value).startswith("data:image"):
        return str(response.value)

    CHART_DIR.mkdir(parents=True, exist_ok=True)
    path = CHART_DIR / f"chart_{uuid.uuid4().hex}.png"
    response.save(str(path))
    return str(path)
