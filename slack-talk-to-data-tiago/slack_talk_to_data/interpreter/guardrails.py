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
OFF_TOPIC = "off_topic"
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
    OFF_TOPIC: (
        "I can only answer questions the company data can answer: users, "
        "sessions, subscriptions, trials and payments."
    ),
    CHECK_FAILED: (
        "I couldn't check your question right now. Please try again in a moment."
    ),
}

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
