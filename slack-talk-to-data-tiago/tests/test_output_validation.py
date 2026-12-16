"""Tests for validate(): verifier + output GuardRails + formatting together."""

from slack_talk_to_data.engine import EngineResult
from slack_talk_to_data.interpreter.guardrails import (
    BULK_EXPORT,
    FULL_DATA_REQUEST,
    OFF_TOPIC,
    REFUSALS,
)
from slack_talk_to_data.output_validation import OutputGuard, Reply, Retry, validate
from slack_talk_to_data.output_validation.reply import (
    CANNOT_ANSWER,
    CHART_CAPTION,
    PERSONAL_BLOCKED,
)
from slack_talk_to_data.output_validation.verifier import ENGINE_ERROR, UNBACKED_NUMBER

KNOWN = ["users", "sessions", "subscriptions", "trials", "payments"]
CONTACT = "<@U123>"


def result(
    text="31165",
    value_type="number",
    sql="SELECT COUNT(*) FROM users",
    evidence=(31165.0,),
    **kwargs,
):
    return EngineResult(
        kind=kwargs.pop("kind", "text"),
        text=text,
        value_type=value_type,
        queries=[{"sql": sql, "columns": kwargs.pop("columns", ["n"]), "row_count": 1}],
        evidence=list(evidence),
        **kwargs,
    )


def check(engine_result, **kwargs):
    kwargs.setdefault("known_tables", KNOWN)
    kwargs.setdefault("contact", CONTACT)
    return validate(engine_result, **kwargs)


def test_number_answer_is_formatted_with_its_source():
    assert check(result()) == Reply(text="31,165\n_Source: users_")


def test_text_answer_is_escaped_with_its_source():
    reply = check(result(text="There are 31165 users <!here>", value_type="string"))
    assert reply.text == "There are 31165 users &lt;!here&gt;\n_Source: users_"


def test_chart_gets_caption_and_source(tmp_path):
    png = tmp_path / "c.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 10)
    chart = result(
        kind="chart",
        text="",
        value_type="chart",
        chart_path=str(png),
        sql="SELECT 1 FROM payments",
    )

    assert check(chart) == Reply(
        text=CHART_CAPTION + "\n_Source: payments_", chart_path=str(png)
    )


def test_cut_table_carries_its_sql_for_a_full_data_follow_up():
    rows = [{"day": f"2025-01-{i:02d}", "sessions": i} for i in range(1, 31)]
    sql = "SELECT day, COUNT(*) AS sessions FROM sessions GROUP BY day"
    table = result(
        text="", value_type="dataframe", sql=sql, table=rows, table_row_count=365
    )

    reply = check(table)

    assert "Showing 20 of 365 rows" in reply.text
    assert reply.text.endswith("_Source: sessions_")
    assert (reply.truncated_sql, reply.truncated_rows) == (sql, 365)


def test_short_table_has_no_sql_kept():
    rows = [{"country": "US", "n": 1}]
    reply = check(
        result(text="", value_type="dataframe", table=rows, table_row_count=1)
    )
    assert reply.truncated_sql is None and reply.truncated_rows is None


def test_first_failed_check_asks_for_a_retry_then_gives_up():
    invented = result(text="About 40,000 users", value_type="string")

    assert check(invented) == Retry(UNBACKED_NUMBER)
    assert check(invented, attempts=1) == Reply(
        text=CANNOT_ANSWER, failure=UNBACKED_NUMBER
    )


def test_engine_errors_never_leak_details():
    error = EngineResult(kind="error", error="psycopg2 password failed")
    assert check(error) == Retry(ENGINE_ERROR)
    reply = check(error, attempts=1)
    assert reply.text == CANNOT_ANSWER
    assert check(None) == Reply(text=CANNOT_ANSWER, failure="no_result")


def test_refusal_wins_over_any_result():
    reply = check(
        result(), refusal_category=OFF_TOPIC, refusal_reason=REFUSALS[OFF_TOPIC]
    )
    assert reply == Reply(text=REFUSALS[OFF_TOPIC])


def test_bulk_export_refusal_names_the_contact():
    reply = check(
        None, refusal_category=BULK_EXPORT, refusal_reason=REFUSALS[BULK_EXPORT]
    )
    assert (
        reply.text
        == REFUSALS[BULK_EXPORT] + " For full datasets, please contact <@U123>."
    )


def test_full_data_request_gives_the_sql_and_contact():
    last = {"sql": "SELECT day FROM sessions WHERE x > 1", "row_count": 365}

    reply = check(
        None,
        refusal_category=FULL_DATA_REQUEST,
        refusal_reason=REFUSALS[FULL_DATA_REQUEST],
        last_truncated=last,
    )

    assert reply.text == (
        "Here is the query behind that table (365 rows):\n"
        "```\nSELECT day FROM sessions WHERE x &gt; 1\n```\n"
        "For the complete dataset, please contact <@U123>."
    )


def test_full_data_request_without_a_cut_table():
    reply = check(
        None,
        refusal_category=FULL_DATA_REQUEST,
        refusal_reason="x",
        last_truncated=None,
    )
    assert reply.text == (
        "There's no cut-off table in this thread to complete. "
        "For full datasets, please contact <@U123>."
    )


def test_personal_information_in_an_answer_is_blocked():
    answer = result(
        text="",
        value_type="dataframe",
        table=[{"email": "a@b.co"}],
        table_row_count=1,
        columns=["email"],
    )
    assert check(answer, guard=OutputGuard()) == Reply(
        text=PERSONAL_BLOCKED, failure="personal_data_in_answer"
    )


def test_secret_in_an_answer_is_blocked():
    answer = result(text="Host db.example.test has 31165 users", value_type="string")
    reply = check(answer, guard=OutputGuard(["db.example.test"]))
    assert reply == Reply(text=CANNOT_ANSWER, failure="secret_in_answer")
