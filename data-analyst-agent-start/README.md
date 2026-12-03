# DataAnalystAgent

A lightweight orchestration layer that chains two existing LangGraph projects into a single pipeline:

1. **`data-cleaning-agent`**: LLM-driven data cleaning
2. **`eda-workflow`**: automated first-pass exploratory data analysis

Flow: **raw CSV → PII guardrail → clean data → EDA report**

## Why this project exists

`DataAnalystAgent` demonstrates agent-to-agent orchestration without rewriting either sub-project. The parent graph handles state passing, input guardrails (PII detection), and conditional routing (e.g. blocking the pipeline when PII is found, or skipping EDA when cleaning fails).

## How it works

The parent graph in `data_analyst_agent/orchestrator.py` has three nodes:

```text
START → pii_check ─┬─ "clean_data" → clean_data ─┬─ "run_eda" → run_eda → END
                   └─ "end" ───────→ END          └─ "end" ───→ END
```

| Node | What it does |
|---|---|
| `pii_check` | Checks the column names against PII patterns (email, phone, SSN, …) before any data reaches the LLM. |
| `clean_data` | Invokes the cleaning sub-graph with `data_raw`, `user_instructions`, `max_retries` and `retry_count`, then stores `data_cleaned` and the full `cleaning_response`. |
| `run_eda` | Invokes the EDA sub-graph, passing `data_cleaned` in as its `dataframe` input, and stores the result in `eda_response`. |

Two routing functions decide where the pipeline goes next:

- **`route_after_pii_check`**: if any column is flagged as PII, it goes to `END`; otherwise it goes to `clean_data`.
- **`route_after_cleaning`**: goes to `run_eda` only if cleaning succeeded. It ends early when any of these is true:
  - the cleaning sub-graph reported a `data_cleaner_error` (its code still failed after all retries)
  - no cleaned data came back
  - the cleaned data has no rows

  Each early stop logs a warning that says why.

After a run, read the results with `get_data_cleaned()`, `get_eda_summary()`, `get_eda_recommendations()`, `get_eda_results()` and `get_pii_flags()`.

## Setup

### Prerequisites
- Python 3.10 or 3.11
- Poetry
- OpenAI API key

### Link your Week 3 and Week 4 projects
Open `pyproject.toml` and point these two paths at your own Week 3 and Week 4 project folders (relative to this folder):

```toml
data-cleaning-agent = { path = "../data-cleaning-agent-start", develop = true }
eda-workflow = { path = "../eda-workflow-start", develop = true }
```

### Install
From this folder:

```bash
poetry lock
poetry install
```

Copy the example environment file and fill in your key:

```bash
cp .env.example .env
```

Then edit `.env` and set your OpenAI API key:

```bash
OPENAI_API_KEY=sk-your-key-here
```

## Run example

```bash
poetry run python example_usage.py
```

The script reads `data/cafe_sales.csv` (change `csv_path` in `example_usage.py` to use another file) and prints a preview of the cleaned data, the EDA summary and the EDA recommendations. A successful run looks like this (the model writes new text on each run, so yours will differ):

```text
=== Cleaned Data Preview ===
  transaction_id    item  ...  total_spent  transaction_date
0    txn_1961373  coffee  ...          4.0        2023-09-08
1    txn_4977031    cake  ...         12.0        2023-05-16

=== EDA Summary ===
The analysis reveals significant data quality concerns, particularly in the 'item'
column with numerous 'error' and 'unknown' entries, ...

=== EDA Recommendations ===
1. Clean the 'item' column by addressing 'error' and 'unknown' entries, ...
```

If cleaning fails, the preview, summary and recommendations all print as "No … produced", and the log shows `Cleaning failed, skipping EDA: <error>`.

## Project structure

```text
data-analyst-agent/
├── data/
│   └── cafe_sales.csv
├── data_analyst_agent/
│   ├── __init__.py
│   ├── guardrails.py
│   └── orchestrator.py
├── .env.example
├── .gitignore
├── example_usage.py
├── poetry.lock
├── pyproject.toml
└── README.md
```

- **`orchestrator.py`**: the `DataAnalystAgent` class and the parent graph (nodes, routing functions and graph assembly).
- **`guardrails.py`**: PII column detection guardrail.
- **`example_usage.py`**: runs the full pipeline on `data/cafe_sales.csv` and saves the graph diagram.

`.env` and `graph.png` are created locally and kept out of git by `.gitignore`.

## Graph visualization

Running `example_usage.py` generates a `graph.png` diagram of the orchestration graph.

## LangSmith (optional)

To enable tracing, set the LangSmith variables in your `.env` file. If they are not set, the pipeline runs normally without tracing.

## Notes
- Both sub-projects are linked as **local path dependencies** in `pyproject.toml`. When you run `poetry install`, Poetry resolves them from those local paths rather than from PyPI.
- A PII guardrail runs before any LLM call and blocks the pipeline if sensitive columns are detected.
- If cleaning fails, EDA is skipped.
- The cleaning step comes from the Week 3 project. Its prompt renames columns to snake_case as the **last** cleaning step, so the code the model writes doesn't use old column names after renaming them.

## Troubleshooting

**`openai.AuthenticationError: Error code: 401 ... invalid_api_key`**
OpenAI rejected the key in `.env`. Check that the line reads exactly `OPENAI_API_KEY=sk-...`, with no extra characters before `sk-`, no quotes and no spaces. If the key is typed correctly, it may have been revoked: create a new one at https://platform.openai.com/api-keys.

**`Cleaning failed, skipping EDA: An error occurred during data cleaning: '<column name>'`**
The cleaning code the model wrote used a column name that no longer exists, and all retries failed. This usually happens when the code renames columns partway through and later uses the original names. The Week 3 prompt now prevents this by renaming columns last. If you see it again, check the cleaning prompt in `data-cleaning-agent-start/data_cleaning_agent/data_cleaning_agent.py`. The model writes new code on every run, so occasional failures can still happen. Rerunning often works.

**The pipeline ends straight after the PII check**
A column name matched a PII pattern in `guardrails.py` (for example `email` or `phone`). Remove or rename that column, or adjust `PII_PATTERNS` if the match is a false positive. `get_pii_flags()` lists the flagged columns.
