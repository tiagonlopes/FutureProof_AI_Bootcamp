# Project Context: Talk to Your Data Agent (Slack)

## Project Overview

A Slack agent that answers natural-language questions about the company's data. People ask in plain language, in Slack, and get back an answer based on the company database. The agent is built on **LangGraph**, which runs each question through its steps, and uses **PandasAI v3** to reason over the data.

**Why it exists:** today, getting an answer from the database means writing a query or asking an analyst. This agent lets anyone in the team ask directly, in the tool they already use, and get an answer they can trust.

**Core principle:** every answer must come from the database. The agent never invents, estimates or fills in data that is not there. If the data cannot answer a question, the agent says so.

## System Scope

**In scope**

- Taking questions as Slack messages and replying in Slack.
- Answering questions about data in the connected database, using read-only access.
- Replying with **text**, or with a **chart** when the user asks for a visual.
- Using a **semantic layer** so the agent reads tables, columns and business measures the way the business defines them.
- Guardrails on the way in (off-topic, unsafe or data-changing requests) and on the way out (answers not backed by the data).
- Saying clearly when a question cannot be answered from the available data.

**Out of scope**

- Creating, changing or deleting data in the database.
- Answering from general knowledge, the internet or any source other than the connected database.
- Producing invented, synthetic or "example" figures presented as real data.
- Writing or maintaining the semantic layer. The agent reads it as an input; it is reused from the week 2 text-to-SQL-assistant.
- Channels other than Slack, scheduled reports and standing dashboards.

## Architecture Summary

![Architecture diagram](docs/architecture.png)

*Editable source: [docs/architecture.excalidraw](docs/architecture.excalidraw). It opens in [excalidraw.com](https://excalidraw.com) or the Excalidraw VS Code extension.*

The system has three subsystems on the path every question takes, an orchestrator that runs them, a separate setup step, and an external environment.

| Part | Role |
|---|---|
| **Slack** | Where users ask questions and receive answers. |
| **Orchestrator (LangGraph)** | Runs every question through the three subsystems as one graph, with each subsystem as a node. It carries the question's state from step to step, sends refused questions straight to Output Validation, sends an answer that fails its check back to the Engine once, and keeps each Slack thread's history apart. It decides the order of steps, not the answers. |
| **Interpreter** | **Input Taker** receives the message and works out the question: it checks it against the semantic layer, picks the tables the Engine needs and notes whether a chart was requested. **GuardRails** stops off-topic, unsafe, data-changing, personal-information and bulk-export requests before they reach the engine, using fixed rules and then an LLM check; if the check can't run, the question is refused. |
| **Engine** | **PandasAI v3 Reasoner** turns the question into an analysis of the database, guided by the semantic layer, and produces a text answer or a chart. |
| **Output Validation** | **Output Verifier** checks that the answer is backed by the data that was retrieved: it must come from a real query on known tables, with no data written into the code, and every number in a text answer must appear in the rows returned. An answer that fails is retried once with all tables, then replaced by "can't answer". It also puts the answer in a form Slack can show: tables of at most 20 rows (with a note when cut) and a footer naming the tables used. **GuardRails** blocks answers that contain personal information or secrets. When a table was cut, asking for the full data in the thread returns the SQL query and who to contact for the complete dataset. |
| **Setup** (once, at start-up) | Loads the env file, configures PandasAI, loads the semantic layer and builds the graph. It is not a step a question goes through, so it sits outside the engine and the graph. |
| **External Environment** | **Env file:** keys and settings, read at start-up. **Semantic layer:** PandasAI schema (YAML) that describes tables, columns, measures and how they join. **Database (dbase):** the source of truth for every answer. |

**How a question flows**

1. A user posts a question in Slack, which hands it to the Orchestrator.
2. The Interpreter takes the message and checks it against the input guardrails. A refused question skips step 3.
3. The Engine's Reasoner uses the semantic layer to understand the data, queries the database and builds a text or chart answer.
4. Output Validation checks the answer against the retrieved data and the output guardrails. If the check fails, the Engine tries once more with all tables. Refusals pass through here too.
5. The answer, or a clear "can't answer this from the data", goes back to Slack.

## Key Inputs and Outputs

**Inputs**

- **Slack message:** a natural-language question, which may ask for a chart.
- **Database:** the company data. The current semantic layer covers users, sessions, subscriptions, trials and payments. Active users are worked out from subscriptions: every user, free plan included, with a subscription that has started and has no end date or one after today. The acronyms DAU, WAU and MAU are login counts from sessions. The optional `ANALYSIS_DATE` setting fixes the date the agent treats as today (2026-09-26 for the current data). A question only about dates after today is refused (`future_period`), so the bot never shows a zero for a period that hasn't happened yet.
- **Semantic layer:** business meaning for tables, columns and measures. Examples: revenue comes only from payments, and churn is read from the subscription end date.
- **Env file:** credentials and settings, read once at start-up.

**Outputs**

- **Text answer** posted in Slack, based on the database.
- **Chart** posted in Slack when a visual is requested.
- **Table** of at most 20 rows, with a note when it was cut. Asking for the full data then returns the SQL query and the contact for the complete dataset.
- **Source footer** naming the tables each answer was read from.
- **Refusal or clarification** when a question is out of scope, unsafe, or cannot be answered from the data.

## Design Rationale

| User need or constraint | Design response |
|---|---|
| Ask questions without SQL, in the tool people already use | Slack as the only interface; natural-language input. |
| Answers must be trustworthy, with no invented data | The database is the only source. Guardrails sit on both sides of the engine, and an Output Verifier checks each answer against the retrieved data before it is sent. |
| The agent must understand business terms correctly | A semantic layer, passed to PandasAI as its schema, tells the Reasoner what each table, column and measure means. Reusing the week 2 layer keeps definitions consistent with the text-to-SQL-assistant. |
| Some answers are better as visuals | PandasAI v3 can return either text or charts, and the output path handles both. |
| Clear, maintainable structure | Interpreter, Engine and Output Validation each have one job and can be changed or tested on their own. They don't depend on LangGraph: the graph's nodes only call into them. Setup is kept off the per-question path, so each question only passes through the steps that act on it. |
| Protect the data | Access is read-only, and requests to change data are rejected at the input guardrails. The question's state in the graph never holds datasets or credentials. |
| Room to grow: more steps, follow-up questions, handing a question to a person, more users | LangGraph orchestrates the flow. New steps are new nodes, follow-ups use each Slack thread's saved state, and a question can be paused for a person with LangGraph's interrupt. Today the history is kept in memory; keeping it across restarts or several processes needs its own writable store, never the read-only database. |
