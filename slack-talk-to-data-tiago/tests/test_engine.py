"""Tests for the PandasAI v3 Reasoner. pai.chat is mocked: no OpenAI or DB calls."""

import base64
import io
import json
from dataclasses import asdict

import pandas as pd
import pytest
from pandasai.core.response import (
    ChartResponse,
    DataFrameResponse,
    ErrorResponse,
    NumberResponse,
    StringResponse,
)
from PIL import Image

from slack_talk_to_data.engine import EngineResult, ask
from slack_talk_to_data.engine import reasoner

DATASETS = ["users_df", "payments_df"]


@pytest.fixture
def chat(monkeypatch):
    """Replace pai.Agent and record what it was built and asked with."""
    calls = []

    def install(response=None, raises=None):
        class FakeAgent:
            def __init__(self, dfs):
                self.dfs = dfs

            def chat(self, question, output_type=None):
                calls.append((question, tuple(self.dfs), output_type))
                if raises:
                    raise raises
                return response

        monkeypatch.setattr(reasoner.pai, "Agent", FakeAgent)
        return calls

    return install


def test_passes_question_and_exactly_the_given_datasets(chat):
    calls = chat(StringResponse("ok", "code"))

    ask("How many users?", DATASETS)

    assert calls == [("How many users?", tuple(DATASETS), None)]


def test_chart_is_forced_only_when_asked_for(chat):
    calls = chat(ChartResponse("exports/charts/c.png", "code"))

    ask("Plot revenue", DATASETS, wants_chart=True)
    ask("Revenue by month", DATASETS)

    assert [c[2] for c in calls] == ["plot", None]


def test_number_response_becomes_text(chat):
    chat(NumberResponse(1234, "result = {'type': 'number', 'value': 1234}"))

    result = ask("How many users?", DATASETS)

    assert result == EngineResult(
        kind="text",
        text="1234",
        value_type="number",
        code="result = {'type': 'number', 'value': 1234}",
    )


def test_string_response_becomes_text(chat):
    chat(StringResponse("Revenue was 10 USD", "code"))

    result = ask("Revenue?", DATASETS)

    assert (result.kind, result.text, result.value_type) == (
        "text",
        "Revenue was 10 USD",
        "string",
    )


def test_dataframe_response_keeps_the_table_as_plain_rows(chat):
    df = pd.DataFrame(
        {
            "country": ["PT", "US"],
            "revenue_usd": [10.5, 20.0],
            "month": pd.to_datetime(["2024-01-01", "2024-02-01"]),
        }
    )
    chat(DataFrameResponse(df, "code"))

    result = ask("Revenue by country", DATASETS)

    assert result.kind == "text"
    assert result.value_type == "dataframe"
    assert "PT" in result.text and "20" in result.text
    assert result.table == [
        {"country": "PT", "revenue_usd": 10.5, "month": "2024-01-01T00:00:00.000"},
        {"country": "US", "revenue_usd": 20.0, "month": "2024-02-01T00:00:00.000"},
    ]


def test_every_result_is_plain_data_for_checkpoints(chat):
    df = pd.DataFrame({"n": pd.Series([1, 2], dtype="int64")})
    chat(DataFrameResponse(df, "code"))

    result = ask("Counts", DATASETS)

    json.dumps(asdict(result))  # raises if anything is not plain data


def test_chart_response_with_file_path(chat):
    chat(ChartResponse("exports/charts/temp_chart.png", "code"))

    result = ask("Plot revenue", DATASETS)

    assert result.kind == "chart"
    assert result.chart_path == "exports/charts/temp_chart.png"


def test_chart_response_as_base64_is_saved_to_exports(chat, tmp_path, monkeypatch):
    monkeypatch.setattr(reasoner, "CHART_DIR", tmp_path)
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2)).save(buffer, format="PNG")
    data_uri = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
    chat(ChartResponse(data_uri, "code"))

    result = ask("Plot revenue", DATASETS)

    assert result.kind == "chart"
    assert result.chart_path.startswith(str(tmp_path))
    assert Image.open(result.chart_path).size == (2, 2)


def test_pandasai_error_response_becomes_error(chat):
    chat(ErrorResponse(last_code_executed="bad code", error="column not found"))

    result = ask("Revenue?", DATASETS)

    assert result.kind == "error"
    assert result.error == "column not found"
    assert result.code == "bad code"


def test_exception_from_pandasai_becomes_error(chat):
    chat(raises=RuntimeError("connection refused"))

    result = ask("Revenue?", DATASETS)

    assert result.kind == "error"
    assert "connection refused" in result.error


@pytest.mark.parametrize("question", ["", "   "])
def test_empty_question_never_reaches_pandasai(chat, question):
    calls = chat(StringResponse("should not happen", "code"))

    result = ask(question, DATASETS)

    assert result.kind == "error"
    assert calls == []
