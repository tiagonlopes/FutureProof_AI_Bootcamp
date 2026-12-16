"""Tests for the PandasAI v3 Reasoner. The Agent is faked: no OpenAI or DB calls."""

import base64
import inspect
import io
import json
from dataclasses import asdict
from decimal import Decimal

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
    """Replace the recording Agent and record what it was built and asked with."""
    calls = []

    def install(response=None, raises=None, queries=(), evidence=()):
        class FakeAgent:
            def __init__(self, dfs):
                self.dfs = dfs
                self.recorded_queries = list(queries)
                self.recorded_evidence = set(evidence)

            def chat(self, question, output_type=None):
                calls.append((question, tuple(self.dfs), output_type))
                if raises:
                    raise raises
                return response

        monkeypatch.setattr(reasoner, "_RecordingAgent", FakeAgent)
        return calls

    return install


def test_passes_question_and_exactly_the_given_datasets(chat):
    calls = chat(StringResponse("ok", "code"))

    ask("How many users?", DATASETS)

    assert len(calls) == 1
    question, dfs, output_type = calls[0]
    assert question.endswith("Question: How many users?")
    assert (dfs, output_type) == (tuple(DATASETS), None)


def test_analysis_date_is_put_in_front_of_the_question(chat):
    calls = chat(StringResponse("ok", "code"))

    ask("How many active users?", DATASETS, today="2026-09-26")
    ask("Plot revenue", DATASETS, wants_chart=True, today="2026-09-26")

    for question, _, _ in calls:
        assert question.startswith("Today is 2026-09-26.")
        assert "CURRENT_DATE" in question  # tells PandasAI not to use it
    assert calls[0][0].endswith("Question: How many active users?")


def test_without_an_analysis_date_only_the_calendar_periods_are_added():
    for today in (None, ""):
        prompt = reasoner.with_today("How many users?", today)
        assert "Today is" not in prompt
        assert prompt == f"{reasoner.CALENDAR_PERIODS}\n\nQuestion: How many users?"


def test_last_year_means_the_previous_calendar_year(chat):
    calls = chat(StringResponse("ok", "code"))

    ask("Payment amount per method, last year?", DATASETS, today="2026-09-26")

    assert "'Last year' means the previous calendar year" in calls[0][0]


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


def test_recorded_queries_and_evidence_reach_the_result(chat):
    query = {"sql": "SELECT COUNT(*) FROM users", "columns": ["n"], "row_count": 1}
    chat(NumberResponse(31165, "code"), queries=[query], evidence={31165.0, 1.0})

    result = ask("How many users?", DATASETS)

    assert result.queries == [query]
    assert result.evidence == [1.0, 31165.0]


def test_table_is_capped_but_keeps_the_total_row_count(chat):
    chat(DataFrameResponse(pd.DataFrame({"n": range(150)}), "code"))

    result = ask("Sessions per day", DATASETS)

    assert len(result.table) == reasoner.MAX_TABLE_ROWS
    assert result.table_row_count == 150


@pytest.fixture
def recording_agent(monkeypatch):
    """A _RecordingAgent whose real query runner is replaced by `rows`."""

    def install(df):
        monkeypatch.setattr(
            reasoner.pai.Agent, "_execute_sql_query", lambda self, query: df
        )
        agent = reasoner._RecordingAgent.__new__(reasoner._RecordingAgent)
        agent._start_recording()
        return agent

    return install


def test_recording_agent_records_each_query_and_its_numbers(recording_agent):
    df = pd.DataFrame(
        {
            "country": ["US", "PT"],
            "revenue": [Decimal("151380.00"), Decimal("10.5")],  # Postgres NUMERIC
            "payments": [12, 3],
            "is_active": [True, False],
            "month": pd.to_datetime(["2024-01-01", "2024-02-01"]),
        }
    )
    agent = recording_agent(df)

    returned = agent._execute_sql_query("SELECT country, revenue FROM payments")

    assert returned is df
    assert agent.recorded_queries == [
        {
            "sql": "SELECT country, revenue FROM payments",
            "columns": ["country", "revenue", "payments", "is_active", "month"],
            "row_count": 2,
        }
    ]
    # Numbers and the row count; no booleans, dates or text.
    assert agent.recorded_evidence == {151380.0, 10.5, 12.0, 3.0, 2.0}


def test_evidence_is_capped(recording_agent, monkeypatch):
    monkeypatch.setattr(reasoner, "MAX_EVIDENCE", 5)
    agent = recording_agent(pd.DataFrame({"n": range(100)}))

    agent._execute_sql_query("SELECT n FROM sessions")

    assert len(agent.recorded_evidence) <= 6  # the cap, plus the row count


def test_pandasai_still_has_the_query_method_we_record():
    """_RecordingAgent overrides a PandasAI internal: re-check on upgrades."""
    method = reasoner.pai.Agent._execute_sql_query
    assert list(inspect.signature(method).parameters) == ["self", "query"]
