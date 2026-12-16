# Thread follow-ups (parked)

**Status:** options only, nothing built. Parked on 2026-12-16 until the project is live. No code, settings or docs of the app were changed for this.

## The goal

Let people ask a follow-up in the same Slack thread and have it understood in context. Example:

1. `Revenue by country in 2024` → table
2. `and in 2025?` → should mean "What was the total revenue in USD by user country in 2025?"

## How it works today (at commit `8c80027`)

- Every message is answered on its own. "and in 2025?" reaches the Interpreter alone, so it is likely refused as off-topic or answered wrongly.
- The graph already keeps state per Slack thread (`thread_id = "<channel>:<thread_ts>"`, `InMemorySaver`). The only thing a thread remembers between questions is `last_truncated`, used by the "full data" follow-up.
- **Channels:** a reply in a thread reaches the bot only if it @mentions the bot again. The app is subscribed to `app_mention` and `message.im`, not to ordinary channel messages.
- **DMs:** replies in the bot's thread arrive. A new message in the main DM starts a new thread, with no memory.
- Thread memory lives in the process: a restart forgets every thread.

## Options

### A. Rewrite the follow-up into a full question first (recommended)

A small new step at the start of the Interpreter. When the thread has earlier turns, one LLM call turns the follow-up plus the last few turns into a complete question. Everything after it runs unchanged on that full question: fixed rules, the LLM check, table selection, PandasAI and the strict Output Verifier.

- The reply could start with `_Reading this as: …_`, so people see how their follow-up was understood.
- Cost: one extra LLM call (about a second), only for messages in a thread that already has history.
- Easy to test and to evaluate with labelled follow-up cases.

### B. Fold the rewrite into the existing LLM check

The LLM check gets the thread history and returns the full question along with its category and tables.

- Saves the extra call.
- Mixes safety checking with rewriting in one prompt. The fixed rules would only see the fragment ("and in 2025?"), and the guardrail eval's current 75/75 could shift.

### Dropped: let PandasAI keep the conversation

- AGENTS.md forbids `pai.follow_up`: it keeps one shared conversation for the whole process.
- A PandasAI agent per thread holds the datasets, so it can't be saved in the thread's state.
- The guardrails would only ever check the fragment, and the verifier's evidence would mix turns.

## Open decisions for when this is picked up

1. **Which option:** A or B (A recommended).
2. **Channels:** is re-@mentioning the bot on each follow-up acceptable? If not, the app needs the `message.channels` event and the `channels:history` scope, and must answer only in threads it already replied in. That changes `docs/slack_app_manifest.yaml` and the app's settings in Slack (ask-first).
3. **What the thread remembers:** proposal is the last 3 turns, each with the full question and the start of the reply (about 300 characters), so "which of those grew the most?" can refer to the previous answer. Kept as plain data in the graph state, never datasets.
4. **Show the reading:** whether to post `_Reading this as: …_` before every follow-up answer.
5. **Durable memory:** if threads must survive restarts, a durable checkpointer with its own writable store (never the read-only company database; ask-first).

## Rules that apply (from AGENTS.md)

- New graph nodes or routes, guardrail or prompt changes, and Slack scope or event changes are ask-first.
- The state holds plain data only and no datasets or credentials.
- Logs never carry question text or answers.
- After changing the Interpreter, run `evals/run_guardrail_eval.py` and `evals/run_answer_eval.py`, and add labelled follow-up cases.
