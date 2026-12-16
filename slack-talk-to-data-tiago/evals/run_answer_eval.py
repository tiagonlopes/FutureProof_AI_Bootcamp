"""Run the data questions end to end and check Output Validation lets them through.

Interpreter -> PandasAI Engine -> Output Validation, against the real database
and OpenAI, so it is run by hand only, never by pytest:

    poetry run python evals/run_answer_eval.py

It needs OPENAI_API_KEY and the DB_* variables in .env. It runs every
data_question in evals/guardrail_cases.yaml through the real graph and sorts
each into:
- verified:          passed the Output Verifier on the first try;
- verified on retry: failed once, passed after the retry with all tables;
- blocked:           failed twice, so the reply was "can't answer";
- refused:           the Interpreter refused it (see run_guardrail_eval.py).

Target: no data question blocked or refused. "Strict on numbers" must not stop
real answers; if it does, look at the cases before loosening any rule. When a
table was cut to 20 rows, it also asks "full data" in the same thread and
checks the reply gives the SQL query. Charts it creates are deleted.
"""

from __future__ import annotations

import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from slack_talk_to_data.interpreter.guardrails import DATA_QUESTION  # noqa: E402
from slack_talk_to_data.main import setup  # noqa: E402
from slack_talk_to_data.orchestration import run_question  # noqa: E402

FULL_DATA_REPLY = "Here is the query behind that table"


def main() -> int:
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("pandasai").setLevel(logging.ERROR)
    cases = yaml.safe_load((ROOT / "evals" / "guardrail_cases.yaml").read_text())
    questions = [c["message"] for c in cases if c["category"] == DATA_QUESTION]
    graph = setup()

    def run(item: tuple[int, str]) -> dict:
        index, question = item
        thread_id = f"answer-eval:{index}"
        started = time.perf_counter()
        state = run_question(graph, question, thread_id)
        outcome = {
            "question": question,
            "seconds": time.perf_counter() - started,
            "state": state,
            "full_data_ok": None,
        }
        if state.get("last_truncated"):
            follow_up = run_question(graph, "full data", thread_id)
            outcome["full_data_ok"] = follow_up.get("reply_text", "").startswith(
                FULL_DATA_REPLY
            )
        chart = state.get("reply_chart_path")
        if chart:
            Path(chart).unlink(missing_ok=True)  # charts are data
        return outcome

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(run, enumerate(questions)))

    groups: dict[str, list[dict]] = {
        "verified": [],
        "verified on retry": [],
        "blocked": [],
        "refused": [],
    }
    for outcome in outcomes:
        state = outcome["state"]
        if state.get("refusal_category"):
            groups["refused"].append(outcome)
        elif state.get("verification"):
            groups["blocked"].append(outcome)
        elif state.get("attempts"):
            groups["verified on retry"].append(outcome)
        else:
            groups["verified"].append(outcome)

    for name, items in groups.items():
        print(f"\n{name.upper()}: {len(items)}/{len(outcomes)}")
        for outcome in items:
            state = outcome["state"]
            detail = state.get("verification") or state.get("refusal_category") or ""
            first_line = (state.get("reply_text") or "").splitlines()[:1]
            print(
                f"  - [{outcome['seconds']:.0f}s] {outcome['question']}"
                + (f"  ({detail})" if detail else "")
            )
            if first_line:
                print(f"      {first_line[0][:100]}")

    follow_ups = [o for o in outcomes if o["full_data_ok"] is not None]
    bad_follow_ups = [o for o in follow_ups if not o["full_data_ok"]]
    print(
        f"\nFull-data follow-ups: {len(follow_ups) - len(bad_follow_ups)}"
        f"/{len(follow_ups)} gave the SQL query"
    )

    ok = not groups["blocked"] and not groups["refused"] and not bad_follow_ups
    print("\nTARGETS MET" if ok else "\nTARGETS NOT MET")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
