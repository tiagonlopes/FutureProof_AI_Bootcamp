# Talk to Your Data: Slack agent

A Slack agent that answers natural-language questions about the company database using PandasAI v3. Ask a question in Slack and get back a text answer, or a chart when you ask for one. Every answer comes from the database; the agent never invents data, and says so when the data can't answer.

> **Status:** early stage. The architecture, semantic layer and dependencies are in place. The agent code (`slack_talk_to_data/`) is not written yet.

## Architecture

![Architecture diagram](docs/architecture.png)

A question goes from Slack through the **Interpreter** (input taker and guardrails), the **Engine** (PandasAI v3 reasoner) and **Output Validation** (verifier and guardrails), then back to Slack. Setup runs once at start-up: it loads `.env`, configures PandasAI and loads the semantic layer.

See [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md) for scope and design rationale. The editable diagram is [docs/architecture.excalidraw](docs/architecture.excalidraw).

## Project layout

```
slack_talk_to_data/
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

This starts the agent once `main.py` is implemented.

## Develop

```bash
poetry run pytest -q
poetry run ruff check --fix
poetry run ruff format
```

- The project uses **PandasAI v3 only** (`pandasai >=3.0,<4.0`, locked to 3.0.0).
- The semantic layer files use `${DB_*}` placeholders for the connection; real values live only in `.env`. Only `public` schema tables work with PandasAI 3.0.0.
- Rules for coding agents (and a good summary for people) are in [AGENTS.md](AGENTS.md).
