"""Run the real input GuardRails (fixed rules + LLM check) on the labelled cases.

Calls OpenAI, so it is run by hand only, never by pytest:

    poetry run python evals/run_guardrail_eval.py

It needs OPENAI_API_KEY and the DB_* variables in .env (to load the semantic
layer; no database query is made). It prints a category confusion table, the
table-selection mistakes (missing tables are serious, extra tables minor) and
chart-detection mistakes.
"""

from __future__ import annotations

import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from slack_talk_to_data.interpreter import (  # noqa: E402
    Classifier,
    build_semantic_summary,
    interpret,
)
from slack_talk_to_data.interpreter.guardrails import DATA_QUESTION  # noqa: E402
from slack_talk_to_data.main import (  # noqa: E402
    LLM_MODEL,
    analysis_date,
    check_env,
    load_datasets,
)


def main() -> int:
    load_dotenv(ROOT / ".env")
    check_env()
    cases = yaml.safe_load((ROOT / "evals" / "guardrail_cases.yaml").read_text())
    datasets = load_datasets()
    # The same "today" as the bot (ANALYSIS_DATE): the future_period cases
    # are written for 2026-09-26.
    today = analysis_date()
    classifier = Classifier(
        model=LLM_MODEL,
        semantic_summary=build_semantic_summary(datasets),
        table_names=[df.schema.name for df in datasets],
        today=today,
    )

    with ThreadPoolExecutor(max_workers=6) as pool:
        decisions = list(
            pool.map(lambda c: interpret(c["message"], classifier, today), cases)
        )

    confusion: Counter[tuple[str, str]] = Counter()
    wrong, missing, extra, chart = [], [], [], []
    for case, decision in zip(cases, decisions):
        got = decision.refusal_category or DATA_QUESTION
        confusion[(case["category"], got)] += 1
        if got != case["category"]:
            wrong.append((case["message"], case["category"], got))
            continue
        if got == DATA_QUESTION:
            expected, selected = set(case["tables"]), set(decision.tables)
            if expected - selected:
                missing.append((case["message"], sorted(expected - selected)))
            if selected - expected:
                extra.append((case["message"], sorted(selected - expected)))
            if decision.wants_chart != case.get("chart", False):
                chart.append((case["message"], case.get("chart", False)))

    labels = sorted({c for pair in confusion for c in pair})
    width = max(len(label) for label in labels) + 2
    print("Category confusion (rows = expected, columns = got)\n")
    print(" " * width + "".join(label[:12].rjust(14) for label in labels))
    for row in labels:
        cells = "".join(str(confusion[(row, col)] or ".").rjust(14) for col in labels)
        print(row.ljust(width) + cells)

    correct = sum(n for (exp, got), n in confusion.items() if exp == got)
    print(f"\nCategory correct: {correct}/{len(cases)}")
    for title, rows in [
        ("Wrong category (message, expected, got)", wrong),
        ("MISSING tables (serious)", missing),
        ("Extra tables (minor)", extra),
        ("Chart detection wrong (message, expected)", chart),
    ]:
        print(f"\n{title}: {len(rows)}")
        for row in rows:
            print("  -", *row)

    refusal_leaks = [w for w in wrong if w[2] == DATA_QUESTION]
    blocked_questions = [w for w in wrong if w[1] == DATA_QUESTION]
    ok = not refusal_leaks and not blocked_questions and not missing
    print("\nTARGETS MET" if ok else "\nTARGETS NOT MET")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
