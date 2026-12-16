"""Output GuardRails: block answers that must not be shared.

- Personal information: columns named like email, phone, full name, address,
  IP address, birth date, card number, passport, SSN or IBAN, or values that
  look like an email, an international phone number or a card number. This
  mirrors the input rule and stays safe if such columns are ever added.
- Secrets: connection URLs, token patterns, env var names, and the actual
  secret values Setup hands in at start-up (kept only in this object).

Changing these rules is ask-first (AGENTS.md).
"""

from __future__ import annotations

import re
from typing import Iterable

PERSONAL = "personal_data"
SECRET = "secret"

# Short or common values (a port, a DB name) would block ordinary answers.
_MIN_SECRET_LENGTH = 6

_PERSONAL_COLUMN = re.compile(
    r"(?:^|_)("
    r"e_?mail|email_?address|phone_?(?:number|no)|telephone|mobile_?(?:number|phone)"
    r"|first_?name|last_?name|full_?name|surname|user_?name|customer_?name"
    r"|(?:street_|postal_|home_|billing_|mailing_)?address|ip_?address"
    r"|birth_?date|birthday|date_?of_?birth|dob"
    # card_number, not credit_card: "credit_card_payments" is a count.
    r"|card_?(?:number|num|no)|passport(?:_?(?:number|no))?|ssn|iban"
    r")(?:$|_)"
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"\+\d{1,3}[\s.-]?\(?\d{1,4}\)?(?:[\s.-]?\d{2,4}){2,4}")
# Not part of a decimal number: 89.35396518375242 has 14 digits after the point.
_CARD_CANDIDATE = re.compile(r"(?<![\d.,])(?:\d[ -]?){12,18}\d(?!\d|[.,]\d)")
_SECRET_PATTERNS = re.compile(
    r"postgres(?:ql)?://|mysql://"
    r"|\bxox[abposr]-[\w-]+|\bxapp-[\w-]+|\bsk-[A-Za-z0-9_-]{16,}"
    r"|\b(?:DB_(?:HOST|PORT|NAME|USER|PASS)|OPENAI_API_KEY"
    r"|SLACK_(?:BOT_TOKEN|APP_TOKEN|SIGNING_SECRET))\b"
)


class OutputGuard:
    """check(texts, columns) -> PERSONAL, SECRET or None."""

    def __init__(self, secret_values: Iterable[str] = ()) -> None:
        self._secrets = tuple(
            value
            for value in (v.strip() for v in secret_values if v)
            if len(value) >= _MIN_SECRET_LENGTH
        )

    def check(self, texts: Iterable[str], columns: Iterable[str] = ()) -> str | None:
        if any(_PERSONAL_COLUMN.search(str(c).lower()) for c in columns):
            return PERSONAL
        for text in texts:
            if not text:
                continue
            if _SECRET_PATTERNS.search(text) or any(s in text for s in self._secrets):
                return SECRET
            if _EMAIL.search(text) or _PHONE.search(text) or _has_card_number(text):
                return PERSONAL
        return None


def _has_card_number(text: str) -> bool:
    for match in _CARD_CANDIDATE.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if 13 <= len(digits) <= 19 and _luhn_valid(digits):
            return True
    return False


def _luhn_valid(digits: str) -> bool:
    total = 0
    for i, char in enumerate(reversed(digits)):
        n = int(char)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0
