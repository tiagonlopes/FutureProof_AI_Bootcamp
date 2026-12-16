"""Tests for Output Validation (pass-through until step 4)."""

from slack_talk_to_data.engine import EngineResult
from slack_talk_to_data.output_validation import Reply, validate
from slack_talk_to_data.output_validation.verifier import CANNOT_ANSWER, CHART_CAPTION


def test_refusal_wins_over_any_result():
    result = EngineResult(kind="text", text="31165")
    assert validate(result, refusal_reason="No.") == Reply(text="No.")


def test_text_and_chart_pass_through():
    assert validate(EngineResult(kind="text", text="31165")) == Reply(text="31165")
    assert validate(EngineResult(kind="chart", chart_path="c.png")) == Reply(
        text=CHART_CAPTION, chart_path="c.png"
    )


def test_errors_and_missing_results_never_leak_details():
    error = EngineResult(kind="error", error="psycopg2 password failed")
    assert validate(error) == Reply(text=CANNOT_ANSWER)
    assert validate(None) == Reply(text=CANNOT_ANSWER)
