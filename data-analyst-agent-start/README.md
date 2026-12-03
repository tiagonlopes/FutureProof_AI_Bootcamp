# DataAnalystAgent

A lightweight orchestration layer that chains two existing LangGraph projects into a single pipeline:

1. **`data-cleaning-agent`**: LLM-driven data cleaning
2. **`eda-workflow`**: automated first-pass exploratory data analysis

Flow: **raw CSV → PII guardrail → clean data → EDA report**

## Why this project exists

`DataAnalystAgent` demonstrates agent-to-agent orchestration without rewriting either sub-project. The parent graph handles state passing, input guardrails (PII detection), and conditional routing (e.g. blocking the pipeline when PII is found, or skipping EDA when cleaning fails).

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
├── example_usage.py
├── pyproject.toml
└── README.md
```

- **`orchestrator.py`** — Orchestrator with TODOs to complete.
- **`guardrails.py`** — PII column detection guardrail.

## Graph visualization

Running `example_usage.py` generates a `graph.png` diagram of the orchestration graph.

## LangSmith (optional)

To enable tracing, set the LangSmith variables in your `.env` file. If they are not set, the pipeline runs normally without tracing.

## Notes
- Both sub-projects are linked as **local path dependencies** in `pyproject.toml`. When you run `poetry install`, Poetry resolves them from those local paths rather than from PyPI.
- A PII guardrail runs before any LLM call and blocks the pipeline if sensitive columns are detected.
- If cleaning fails, EDA is skipped.
