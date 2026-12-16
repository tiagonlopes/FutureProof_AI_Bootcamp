# Talk to Your Data: Slack agent

A Slack agent that answers natural-language questions about the company database. It is built on LangGraph and uses PandasAI v3 to reason over the data. Ask a question in Slack and get back a text answer, or a chart when you ask for one. Every answer comes from the database; the agent never invents data, and says so when the data can't answer.

> **Status:** early stage. The bot answers in Slack (@mentions and DMs, in the thread). The Interpreter checks each question with input guardrails and picks the tables it needs from the semantic layer; the PandasAI Engine answers from the real database; Output Validation checks every answer against the data it was read from before it is posted.

## Architecture

![Architecture diagram](docs/architecture.png)

A question goes from Slack into a **LangGraph** graph that runs it through the **Interpreter** (input taker and guardrails), the **Engine** (PandasAI v3 reasoner) and **Output Validation** (verifier and guardrails), then back to Slack. A refused question skips the Engine but still goes through Output Validation. An answer that fails the Output Verifier goes back to the Engine once, with all tables. Setup runs once at start-up: it loads `.env`, configures PandasAI, loads the semantic layer and builds the graph.

See [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md) for scope and design rationale. The editable diagram is [docs/architecture.excalidraw](docs/architecture.excalidraw).

## Project layout

```
slack_talk_to_data/
  orchestration/        LangGraph graph: state, nodes, build_graph, run_question
  interpreter/          Input Taker, input GuardRails
  engine/               PandasAI v3 Reasoner
  output_validation/    Output Verifier, output GuardRails, Slack formatting
  slack_app/            Slack layer (Bolt app in Socket Mode)
  main.py               Start-up: Setup, then the Slack app
datasets/public/<table>/schema.yaml   Semantic layer (users, sessions, subscriptions, trials, payments)
docs/                   Architecture diagram, Slack app manifest
evals/                  Guardrail and answer evaluations (run by hand)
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

`DATA_CONTACT_SLACK_ID` is optional: set it to the Slack member ID of the person who provides full datasets (their profile → ⋮ → **Copy member ID**). Replies then @mention them; without it they name "Tiago Lopes" in plain text. It is not a secret.

## Slack app setup

The Slack app's settings are recorded in [docs/slack_app_manifest.yaml](docs/slack_app_manifest.yaml), with a comment on each line. The code needs:
- **Socket Mode** on (the bot runs from your machine, no public URL);
- **events** `app_mention` and `message.im`;
- **bot scopes** `app_mentions:read`, `im:history`, `chat:write`, `files:write`;
- the **Messages tab** on, so people can DM the bot.

Two tokens go in `.env`:
- `SLACK_BOT_TOKEN` (`xoxb-…`): **Settings → Install App → Bot User OAuth Token**.
- `SLACK_APP_TOKEN` (`xapp-…`): **Settings → Basic Information → App-Level Tokens**, a token with the `connections:write` scope.

Then invite the bot to a channel: `/invite @Analyst Agent by Tiago`.

To re-apply the settings or recreate the app: api.slack.com/apps → the app → **App Manifest** → **YAML** tab → paste the manifest → **Save Changes** → reinstall the app (**Settings → Install App → Reinstall to Workspace**).

## Run

```bash
poetry run python -m slack_talk_to_data.main
```

This runs Setup, connects to Slack over Socket Mode and answers until you stop it with Ctrl+C. In Slack, @mention the bot in a channel or send it a DM; it replies in the thread, first with "Looking into the data…" and then with the answer or a chart.

### What replies look like

- **Numbers** with thousands separators: `31,165`.
- **Tables** in a monospace block, at most 20 rows. A longer table ends with a note that it is not complete; reply `full data` in the thread to get the SQL query behind it and who to contact for the complete dataset.
- **Charts** as an image with a short caption.
- A **source footer** on every answer, naming the tables it was read from: `_Source: payments, subscriptions, users_`.
- **"Sorry, I couldn't answer that from the company data."** when an answer can't be backed by the data, even after a second try with all tables. Every number in a text answer must appear in the rows the queries returned.

## Develop

```bash
poetry run pytest -q
poetry run ruff check --fix
poetry run ruff format
```

- The project uses **PandasAI v3 only** (`pandasai >=3.0,<4.0`, locked to 3.0.0) and **LangGraph 1.x** (`langgraph >=1.3,<2.0`).
- The semantic layer files use `${DB_*}` placeholders for the connection; Setup fills them from `.env` in memory. Only `public` schema tables work with PandasAI 3.0.0.
- Rules for coding agents (and a good summary for people) are in [AGENTS.md](AGENTS.md).

### Evaluate the input guardrails

```bash
poetry run python evals/run_guardrail_eval.py
```

Runs the real guardrails (fixed rules + LLM check) on the labelled messages in [evals/guardrail_cases.yaml](evals/guardrail_cases.yaml) and prints a category table, table-selection mistakes and chart-detection mistakes. It calls OpenAI, so it is run by hand, never by `pytest`. Run it after changing guardrail rules, the LLM check's prompt or the join paths.

### Evaluate the answers end to end

```bash
poetry run python evals/run_answer_eval.py
```

Runs every data question in the cases through the whole graph (Interpreter, PandasAI and Output Validation) against the real database, and sorts each into verified, verified on retry, blocked or refused. It also checks the `full data` follow-up on cut tables, and deletes the charts it makes. Target: no data question blocked or refused. It calls OpenAI and the database and takes a few minutes, so it is run by hand. Run it after changing the Output Verifier, the output guardrails or the Engine.
