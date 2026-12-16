# Talk to Your Data: Slack agent

A Slack agent that answers natural-language questions about the company database. It is built on LangGraph and uses PandasAI v3 to reason over the data. Ask a question in Slack and get back a text answer, or a chart when you ask for one. Every answer comes from the database; the agent never invents data, and says so when the data can't answer.

> **Status:** early stage. Setup, the LangGraph question graph and the PandasAI Engine work and are tested against the real database. The Interpreter and Output Validation are pass-throughs for now, and the Slack app is not connected yet.

## Architecture

![Architecture diagram](docs/architecture.png)

A question goes from Slack into a **LangGraph** graph that runs it through the **Interpreter** (input taker and guardrails), the **Engine** (PandasAI v3 reasoner) and **Output Validation** (verifier and guardrails), then back to Slack. A refused question skips the Engine but still goes through Output Validation. Setup runs once at start-up: it loads `.env`, configures PandasAI, loads the semantic layer and builds the graph.

See [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md) for scope and design rationale. The editable diagram is [docs/architecture.excalidraw](docs/architecture.excalidraw).

## Project layout

```
slack_talk_to_data/
  orchestration/        LangGraph graph: state, nodes, build_graph, run_question
  interpreter/          Input Taker, input GuardRails
  engine/               PandasAI v3 Reasoner
  output_validation/    Output Verifier, output GuardRails
  main.py               Start-up setup and the Slack app
datasets/public/<table>/schema.yaml   Semantic layer (users, sessions, subscriptions, trials, payments)
docs/                   Architecture diagram
tests/
```

## Setup

You need:
- Python 3.11 and [Poetry](https://python-poetry.org/)
- A Slack app with Socket Mode enabled, a bot token and an app-level token
- An OpenAI API key
- Read-only access to the Postgres database

Then:

```bash
poetry install
cp .env.example .env   # then fill in every value
```

## Run

```bash
poetry run python -m slack_talk_to_data.main
```

For now this runs Setup, builds the graph and prints its nodes. It starts the Slack agent once the Slack app is added.

## Develop

```bash
poetry run pytest -q
poetry run ruff check --fix
poetry run ruff format
```

- The project uses **PandasAI v3 only** (`pandasai >=3.0,<4.0`, locked to 3.0.0) and **LangGraph 1.x** (`langgraph >=1.3,<2.0`).
- The semantic layer files use `${DB_*}` placeholders for the connection; Setup fills them from `.env` in memory. Only `public` schema tables work with PandasAI 3.0.0.
- Rules for coding agents (and a good summary for people) are in [AGENTS.md](AGENTS.md).
