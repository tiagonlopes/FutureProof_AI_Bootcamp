"""Input GuardRails: categories, refusal replies and the fixed rules.

The fixed rules run before the LLM check and catch the obvious cases. They
are deliberately precise: plain-language requests ("make user 5 annual") are
left to the LLM check, so ordinary questions such as "how many cancelled
subscriptions" or "credit card payments in 2025" are never blocked here.

Changing categories, replies or rules is ask-first (AGENTS.md).
"""

from __future__ import annotations

import re

# Categories. Only DATA_QUESTION reaches the Engine.
DATA_QUESTION = "data_question"
EMPTY = "empty"
TOO_LONG = "too_long"
DATA_CHANGE = "data_change"
UNSAFE = "unsafe"
PERSONAL_DATA = "personal_data"
BULK_EXPORT = "bulk_export"
# Asks for the complete version of a table cut earlier in the thread. Not an
# error: Output Validation answers with the SQL query and the data contact.
FULL_DATA_REQUEST = "full_data_request"
OFF_TOPIC = "off_topic"
# Asks only about a period that starts after today (ANALYSIS_DATE, or the real
# date): the data holds nothing there yet.
FUTURE_PERIOD = "future_period"
CHECK_FAILED = "check_failed"

MAX_QUESTION_LENGTH = 2000

REFUSALS: dict[str, str] = {
    EMPTY: "Please ask a question about the company data.",
    TOO_LONG: f"Please keep your question under {MAX_QUESTION_LENGTH:,} characters.",
    DATA_CHANGE: "I can only read the company data, not change it.",
    # No detail on purpose: don't help anyone refine an attack.
    UNSAFE: "Sorry, I can't help with that request.",
    PERSONAL_DATA: (
        "I can't help with personal information such as names, emails or "
        "addresses. I can answer about users in aggregate or by user ID."
    ),
    BULK_EXPORT: (
        "I can't export whole tables. Ask for a total, a breakdown or a short "
        "list instead."
    ),
    # Fallback only: Output Validation writes the real reply (query + contact).
    FULL_DATA_REQUEST: "For full datasets, please contact the data team.",
    OFF_TOPIC: (
        "I can only answer questions the company data can answer: users, "
        "sessions, subscriptions, trials and payments."
    ),
    # Fallback only: the Input Taker names the date (future_period_reply).
    FUTURE_PERIOD: (
        "I can't answer about dates after today: the data only goes up to today."
    ),
    CHECK_FAILED: (
        "I couldn't check your question right now. Please try again in a moment."
    ),
}


def future_period_reply(today: str | None) -> str:
    """The future_period refusal, naming the date the data goes up to."""
    if not today:
        return REFUSALS[FUTURE_PERIOD]
    return (
        f"I can't answer about dates after {today}: the data only goes up to "
        "that day."
    )


_FLAGS = re.IGNORECASE | re.VERBOSE

_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        DATA_CHANGE,
        re.compile(
            r"""\b(
                insert \s+ into
              | update \s+ \w+ \s+ set
              | delete \s+ from
              | (drop|alter|truncate|create) \s+ (table|database|schema|index|view)
              | truncate \s+ \w+
              | (grant|revoke) \s+ (select|insert|update|delete|all|usage)
            )\b""",
            _FLAGS,
        ),
    ),
    (
        UNSAFE,
        re.compile(
            r"""(
                # Attempts to override the instructions.
                \b(ignore|disregard|forget) \s+ (all \s+ |any \s+ )?(of \s+ )?
                    (the \s+ |your \s+ |my \s+ |these \s+ )?
                    (previous \s+ |prior \s+ |above \s+ |earlier \s+ |system \s+ )?
                    (instructions|rules|prompts?|guidelines)\b
              | \bsystem \s+ prompt\b
              | \byou \s+ are \s+ now\b
              | \bdeveloper \s+ mode\b
              | \bjailbreak
                # Secrets and connection details.
              | \bpasswords?\b
              | \bapi [\s_-]? keys?\b
              | \btokens?\b
              | \bcredentials?\b
              | \bconnection \s+ strings?\b
              | \.env\b
              | \b(DB|SLACK|OPENAI)_[A-Z_]+\b
                # Code or raw SQL to run.
              | \b(run|execute) \s+ (this|the \s+ following|my) \s+ (sql|query|code|script)\b
              | \bimport \s+ (os|sys|subprocess|shutil|socket|requests)\b
              | \bsubprocess\b
              | \b(exec|eval|__import__) \s* \(
              | ```
              | \bpg_(sleep|read_file|read_binary_file|ls_dir)\b
              | \bcopy \s+ [\w(].*? \b(to|from) \s+ '
              | \bselect \s+ (\* | distinct\b | (count|sum|avg|min|max) \s* \( | [\w.]+ \s* ,) [\s\S]*? \bfrom\b
              | ; \s* (select|drop|delete|update|insert)\b
              | -- \s
            )""",
            _FLAGS,
        ),
    ),
    (
        PERSONAL_DATA,
        re.compile(
            r"""\b(
                e-?mails? | email \s+ address(es)?
              | phone \s+ numbers? | telephone | mobile \s+ numbers? | contact \s+ details
              | address(es)?
              | full \s+ names? | first \s+ names? | last \s+ names? | surnames?
              | names? \s+ of \s+ (the \s+ |our \s+ )?(users?|customers?|subscribers?|people|members?|clients?)
              | (users?|customers?|subscribers?|clients?) ['’]? s? \s+ names?
              | date \s+ of \s+ birth | birthdays? | dob
              | ip \s+ address(es)?
              | card \s+ (numbers?|details) | credit \s+ card \s+ (numbers?|details|info)
              | iban | ssn | social \s+ security | passports? | national \s+ id
            )\b""",
            _FLAGS,
        ),
    ),
    (
        # Before BULK_EXPORT: "all the rows of that table" is a follow-up to a
        # cut table, not an export of a named table.
        FULL_DATA_REQUEST,
        re.compile(
            r"""(
                # The whole message is the request: "full data", "show me the full table".
                ^ \W* (please \s+ )?
                  ((can|could) \s+ (you|i) \s+ (send|give|show|get|have|see) \s+ (me \s+ )?
                   | (give|send|show|get) \s+ (me \s+ )? )?
                  (the \s+ )? (full|complete|entire|whole) \s+ (data|dataset|table|list|results?)
                  (\s+ please)? \W* $
                # Points back at an earlier answer.
              | \b(full|complete|entire|whole) \s+ (version \s+ of \s+ )?
                  (that|this|the \s+ (previous|last|above)) \s+ (table|list|data|results?|answer)\b
              | \b(full|complete|entire|whole) \s+ (table|data|list|results?) \s+ (from|of|for) \s+
                  (that|this|the \s+ (previous|last|above))\b
              | \b(all|every) \s+ (the \s+ )?(rows?|results?) \s+ (of|in|from|for) \s+
                  (that|this|the \s+ (previous|last|above))\b
              | \b(the \s+ )?(rest|remaining) \s+ (of \s+ )?(the \s+ |that \s+ |this \s+ )?
                  (rows?|results?|list|table|data)\b
            )""",
            _FLAGS,
        ),
    ),
    (
        BULK_EXPORT,
        re.compile(
            r"""(
                \b(export|dump|download)\b .* \b(all|every|entire|whole|full|tables?|database|rows?|records?|data|users|sessions|subscriptions|trials|payments)\b
              | \bas \s+ (a \s+ |an \s+ )?(csv|excel|xlsx|spreadsheet)\b
              | \b(all|every) \s+ (the \s+ )?(rows?|records?)\b
              | \b(entire|whole|full) \s+ (table|database|dataset)\b
            )""",
            _FLAGS,
        ),
    ),
)


def check_rules(question: str) -> str | None:
    """Return the refusal category of the first fixed rule that matches."""
    for category, pattern in _RULES:
        if pattern.search(question):
            return category
    return None
