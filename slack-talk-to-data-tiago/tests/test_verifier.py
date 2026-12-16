"""Tests for the Output Verifier, using crafted Engine results."""

import io

import pytest
from PIL import Image

from slack_talk_to_data.engine import EngineResult
from slack_talk_to_data.output_validation.verifier import (
    CHART_MISSING,
    ENGINE_ERROR,
    HARDCODED_DATA,
    NO_DATA_QUERY,
    UNBACKED_NUMBER,
    UNKNOWN_TABLE,
    UNREADABLE_QUERY,
    has_hardcoded_data,
    queried_tables,
    tables_in_sql,
    unbacked_numbers,
    verify,
)

KNOWN = ["users", "sessions", "subscriptions", "trials", "payments"]


def answer(
    text="31165",
    value_type="number",
    sql="SELECT COUNT(*) FROM users",
    evidence=(31165.0, 1.0),
    **kwargs,
):
    return EngineResult(
        kind=kwargs.pop("kind", "text"),
        text=text,
        value_type=value_type,
        queries=[{"sql": sql, "columns": ["n"], "row_count": 1}] if sql else [],
        evidence=sorted(evidence),
        **kwargs,
    )


def test_answer_from_a_real_query_passes():
    assert verify(answer(), "How many users?", KNOWN) is None


def test_engine_error_fails():
    assert verify(EngineResult(kind="error", error="x"), "q", KNOWN) == ENGINE_ERROR


def test_answer_without_any_query_fails():
    assert verify(answer(sql=None), "q", KNOWN) == NO_DATA_QUERY


def test_constant_select_is_not_data():
    """Seen in practice: SELECT '...cannot be calculated...' AS message."""
    result = answer(
        text="NPS cannot be calculated",
        value_type="string",
        sql="SELECT 'NPS cannot be calculated' AS message",
    )
    assert verify(result, "NPS?", KNOWN) == NO_DATA_QUERY


def test_unknown_table_fails():
    assert (
        verify(answer(sql="SELECT COUNT(*) FROM employees"), "q", KNOWN)
        == UNKNOWN_TABLE
    )


def test_unreadable_query_fails():
    assert verify(answer(sql="SELEC FROM WHERE ((("), "q", KNOWN) == UNREADABLE_QUERY


def test_cte_names_are_not_tables():
    sql = (
        "WITH paid AS (SELECT * FROM payments) "
        "SELECT u.country, SUM(p.amount) FROM paid p "
        "JOIN subscriptions s ON s.subscription_id = p.subscription_id "
        "JOIN users u ON u.user_id = s.user_id GROUP BY 1"
    )
    assert tables_in_sql(sql) == {"payments", "subscriptions", "users"}


def test_queried_tables_follow_the_semantic_layer_order():
    result = answer(sql="SELECT 1 FROM payments p JOIN users u ON TRUE")
    assert queried_tables(result, KNOWN) == ["users", "payments"]


@pytest.mark.parametrize(
    "code",
    [
        "import pandas as pd\ndf = pd.DataFrame({'country': ['US'], 'revenue': [151380]})",
        "s = pd.Series([1, 2, 3])",
        "result = {'type': 'number', 'value': 31165}",
    ],
)
def test_hard_coded_data_is_caught(code):
    assert has_hardcoded_data(code)
    assert verify(answer(code=code), "q", KNOWN) == HARDCODED_DATA


@pytest.mark.parametrize(
    "code",
    [
        "df = execute_sql_query('SELECT COUNT(*) AS n FROM users')\n"
        "result = {'type': 'number', 'value': int(df['n'][0])}",
        "df = pd.DataFrame(rows, columns=['a', 'b'])",
        "result = {'type': 'dataframe', 'value': df}",
        "this is not python",
    ],
)
def test_code_that_uses_the_data_passes(code):
    assert not has_hardcoded_data(code)


# --- Strict numbers -------------------------------------------------------


@pytest.mark.parametrize(
    "text, evidence",
    [
        ("There are 31,165 users.", [31165]),
        ("Revenue was $151,380.00 in 2024.", [151380]),
        ("Average is 12.35 minutes.", [12.3456]),
        ("Churn was 4.2% in 2025.", [0.04213]),
        ("Churn was 4.2% in 2025.", [4.2134]),
        ("Change: -15 users.", [-15]),
        ("Returned 3 rows.", [3]),
    ],
)
def test_numbers_backed_by_the_data_pass(text, evidence):
    assert unbacked_numbers(text, "", evidence) == []


def test_invented_number_fails():
    assert unbacked_numbers("There are 32,000 users.", "", [31165]) == ["32,000"]
    result = answer(text="About 32,000 users.", value_type="string")
    assert verify(result, "How many users?", KNOWN) == UNBACKED_NUMBER


def test_rounding_must_match_the_shown_precision():
    assert unbacked_numbers("12.4", "", [12.3456]) == ["12.4"]
    assert unbacked_numbers("12.3", "", [12.3456]) == []


def test_numbers_from_the_question_dates_and_years_are_skipped():
    text = "Top 10 countries from 2024-01-01 to 2024-12-31 at 09:30: in March 2025."
    assert unbacked_numbers(text, "top 10 countries", [1.0]) == []


def test_number_answer_equal_to_a_row_count_passes():
    result = answer(text="42", evidence=[42.0])
    assert verify(result, "How many trials?", KNOWN) is None


def test_tables_skip_the_number_check():
    result = answer(text="anything 999", value_type="dataframe", evidence=[])
    assert verify(result, "q", KNOWN) is None


# --- Charts ---------------------------------------------------------------


def test_chart_must_be_a_real_png(tmp_path):
    png = tmp_path / "c.png"
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2)).save(buffer, format="PNG")
    png.write_bytes(buffer.getvalue())
    not_png = tmp_path / "c.txt"
    not_png.write_text("nope")

    def chart(path):
        return answer(kind="chart", text="", value_type="chart", chart_path=str(path))

    assert verify(chart(png), "Plot", KNOWN) is None
    assert verify(chart(not_png), "Plot", KNOWN) == CHART_MISSING
    assert verify(chart(tmp_path / "missing.png"), "Plot", KNOWN) == CHART_MISSING
