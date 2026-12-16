# AGENTS.md

## Project overview
A Slack agent that answers natural-language questions about the company database using PandasAI v3. It replies with text, or with a chart when the user asks for one. Every answer must come from the database: never invent, estimate or fill in data. Read `PROJECT_CONTEXT.md` for scope and design rationale, and `docs/architecture.png` for the diagram.

**LangGraph is the framework for the agent.** Every question runs through one LangGraph graph: Interpreter → Engine → Output Validation. PandasAI does not replace it and it does not replace PandasAI: PandasAI v3 is the Reasoner inside the Engine node, and LangGraph orchestrates the steps around it. The graph is how the agent grows: new steps, follow-ups per Slack thread, handing a question to a person, and more load.

Code lives in `slack_talk_to_data/`, one package per subsystem in the diagram:
- `orchestration/`: the LangGraph graph. `state.py` (the state a question carries), `nodes.py` (one thin node per subsystem step), `graph.py` (`build_graph`, `run_question`).
- `interpreter/`: Input Taker and input GuardRails.
- `engine/`: the PandasAI v3 Reasoner, and nothing else.
- `output_validation/`: Output Verifier and output GuardRails.
- `slack_app.py`: the Slack layer, a Bolt app in Socket Mode (`create_app`, `handle_event`, `start`).
- `main.py`: start-up. Setup (load `.env`, configure PandasAI with LiteLLM and OpenAI, load the semantic layer, build the graph), then start the Slack app.

The Slack app's settings (Socket Mode, events, scopes) are in `docs/slack_app_manifest.yaml`.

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
- In `schema.yaml`, connection values are `${DB_*}` placeholders that Setup fills from `.env`, in memory. Never write real values there. Only `public` tables work: PandasAI 3.0.0 cannot query other Postgres schemas.
- Loading a dataset pulls no rows: PandasAI returns a lazy `VirtualDataFrame` and the SQL runs in Postgres when a question is asked.
- Revenue comes only from `payments`. `payments` has no `user_id`, so reach users through `subscriptions`.
- Read churn from `subscriptions.end_date`, never from `status`.
- `users.country` and `users.device_type` are signup values, not current ones.
- PandasAI writes charts to `exports/charts/`. Never commit anything in `exports/` or any data file.

## Conventions

### Question flow
- Keep the question flow Slack → `interpreter` → `engine` → `output_validation` → Slack, as nodes of the LangGraph graph in `orchestration/`. The Slack layer only calls `run_question`: it never calls a subsystem or PandasAI directly, and `engine` never posts to Slack.
- Every reply, refusals included, goes through `output_validation` before it is posted. A refused question skips the Engine node but still reaches the Output Validation node.
- Setup runs once at start-up from `main.py`: it builds and compiles the graph. Keep it out of `engine/` and `orchestration/`.

### Slack
- The bot answers @mentions in channels (`app_mention`) and direct messages (`message.im`), and always replies in the message's thread. Other messages, edits (`subtype`) and bot messages are ignored. Reaction events are received and ignored on purpose.
- The Slack layer passes the raw message text to `run_question`, with `thread_id` = `"<channel>:<thread_ts>"`. Cleaning the text (removing `<@U…>` mentions) is the Input Taker's job.
- It posts only what Output Validation produced, plus two fixed status lines (`WORKING` while the graph runs, `CHART_NOT_POSTED` if Slack refuses a chart upload). Never post errors or technical details.
- Delete each chart PNG once it has been uploaded: charts are data.
- Logs carry event type, channel and timing, never question text or answers.
- `run_question` never raises: on an unexpected failure it returns Output Validation's "can't answer" reply. Messages in the same thread run one at a time.
- Only `SLACK_BOT_TOKEN` and `SLACK_APP_TOKEN` are needed (Socket Mode). They are checked when Slack starts, so `setup()` works without them.

### LangGraph
- LangGraph is the only orchestration framework: `langgraph >=1.3,<2.0` in `pyproject.toml`. Use its graph API (`StateGraph`, `START`, `END`, `add_conditional_edges`, checkpointers, `interrupt`). Do not add LangChain chains, agents or LLM wrappers (`langchain`, `langchain-openai`): PandasAI talks to the LLM through LiteLLM.
- Nodes are thin: read the state, call one subsystem, return the fields they change. Subsystem logic stays in `interpreter/`, `engine/` and `output_validation/`, which never import LangGraph and can be tested on their own.
- State (`orchestration/state.py`) holds plain data only: str, bool, numbers, None, lists and dicts. Put dataclasses in as dicts (`dataclasses.asdict`). LangGraph's checkpoint serializer warns about custom classes and will block them in a future version.
- Never put datasets, connections or credentials in the state: checkpoints may be written to disk. `build_graph` binds the datasets to the Engine node.
- Checkpoints are kept per Slack thread (`thread_id` = the Slack thread). The first node resets every per-question field, so nothing from an earlier question in the thread leaks into the next.
- The checkpointer is `InMemorySaver`: history is lost on restart and not shared between processes. A durable checkpointer needs its own writable store, never the read-only company database.
- Growing the agent means adding nodes and edges: a retry from Output Validation back to the Engine, a clarifying question, a hand-off to a person with `interrupt()`. Keep the graph diagram in `graph.py`'s docstring up to date.
- LangSmith tracing stays off. It would send questions, SQL and results to an outside service.

### PandasAI
- PandasAI v3 is the only PandasAI version in this project: `pandasai >=3.0,<4.0` in `pyproject.toml`, plus its v3 extensions `pandasai-litellm` and `pandasai-sql`. Use the v3 API (`pai.config.set`, `pai.load` or `DatasetLoader`, `df.chat` or `pai.chat`). Never use the deprecated `SmartDataframe` or `SmartDatalake`, or code copied from PandasAI v2 docs and examples.
- Do not use `pai.follow_up`: it keeps one shared conversation for the whole process. Follow-ups go through the graph's per-thread state.

### General
- Use paths relative to the project root, never absolute paths.
- Tests never call the real Slack, database or OpenAI. Mock them. Graph tests fake the Engine node's `ask`. Slack tests use a fake `WebClient` and block real Slack API calls.

## Ask first
- Before installing a new dependency, or changing the PandasAI or LangGraph version.
- Before adding, moving or merging a subsystem or component, including a new graph node or route. The code, `PROJECT_CONTEXT.md` and `docs/architecture.*` must stay in step.
- Before switching to a durable checkpointer or turning on LangSmith tracing.
- Before adding a Slack scope or event, or changing `docs/slack_app_manifest.yaml`. The manifest must match the app's settings in Slack.
- Before changing semantic layer definitions or guardrail rules.
- Before deleting or overwriting any file in `datasets/`.
- Never write credentials into code. Read them from environment variables: `SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET`, `SLACK_APP_TOKEN`, `OPENAI_API_KEY`, `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASS`. Never commit `.env`. `.env.example` lists the names only.
