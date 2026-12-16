# AGENTS.md

## Project overview
A Slack agent that answers natural-language questions about the company database using PandasAI v3. It replies with text, or with a chart when the user asks for one. Every answer must come from the database: never invent, estimate or fill in data. Read `PROJECT_CONTEXT.md` for scope and design rationale, and `docs/architecture.png` for the diagram.

Code lives in `slack_talk_to_data/`, one package per subsystem in the diagram:
- `interpreter/`: Input Taker and input GuardRails.
- `engine/`: the PandasAI v3 Reasoner, and nothing else.
- `output_validation/`: Output Verifier and output GuardRails.
- `main.py`: start-up setup (load `.env`, configure PandasAI with LiteLLM and OpenAI, load the semantic layer) and the Slack app in Socket Mode.

The semantic layer is in `datasets/`, and tests are in `tests/`.

## Commands
- Install dependencies: `poetry install`. Use Python 3.11: PandasAI's v3 extensions need Python below 3.12.
- Run Python with `poetry run python`, never the system Python.
- Start the agent: `poetry run python -m slack_talk_to_data.main`
- Run tests: `poetry run pytest -q`
- Lint and format: `poetry run ruff check --fix` and `poetry run ruff format`

## Working with data
- The database is read-only. Never write, update or delete rows or change the schema. The input GuardRails reject requests to change data.
- Answer only from the database and the semantic layer. If the data cannot answer a question, say so. Never give general-knowledge answers, estimates or example figures.
- The semantic layer is in `datasets/<schema>/<table>/schema.yaml` (PandasAI v3 format).
- In `schema.yaml`, connection values are `${DB_*}` placeholders that Setup fills from `.env`. Never write real values there. Only `public` tables work: PandasAI 3.0.0 cannot query other Postgres schemas.
- Revenue comes only from `payments`. `payments` has no `user_id`, so reach users through `subscriptions`.
- Read churn from `subscriptions.end_date`, never from `status`.
- `users.country` and `users.device_type` are signup values, not current ones.
- PandasAI writes charts to `exports/charts/`. Never commit anything in `exports/` or any data file.

## Conventions
- Keep the question flow Slack → `interpreter` → `engine` → `output_validation` → Slack. A subsystem only hands off to the next one: the Slack layer never calls PandasAI directly, and `engine` never posts to Slack.
- Every reply, refusals included, goes through `output_validation` before it is posted.
- Setup runs once at start-up from `main.py`. Keep it out of `engine/`.
- PandasAI v3 is the only PandasAI version in this project: `pandasai >=3.0,<4.0` in `pyproject.toml`, plus its v3 extensions `pandasai-litellm` and `pandasai-sql`. Use the v3 API (`pai.config.set`, `pai.load` or `DatasetLoader`, `df.chat` or `pai.chat`). Never use the deprecated `SmartDataframe` or `SmartDatalake`, or code copied from PandasAI v2 docs and examples.
- Use paths relative to the project root, never absolute paths.
- Tests never call the real Slack, database or OpenAI. Mock them.

## Ask first
- Before installing a new dependency or changing the PandasAI version.
- Before adding, moving or merging a subsystem or component. The code, `PROJECT_CONTEXT.md` and `docs/architecture.*` must stay in step.
- Before changing semantic layer definitions or guardrail rules.
- Before deleting or overwriting any file in `datasets/`.
- Never write credentials into code. Read them from environment variables: `SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET`, `SLACK_APP_TOKEN`, `OPENAI_API_KEY`, `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASS`. Never commit `.env`. `.env.example` lists the names only.
