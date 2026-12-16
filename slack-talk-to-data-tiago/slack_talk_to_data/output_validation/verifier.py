"""Output Verifier: is the answer backed by the data that was retrieved?

`verify` returns a failure reason, or None when the answer passes:
1. it came from at least one real query, and every query reads known tables
   (a constant `SELECT 'text'` is not data);
2. the generated code does not hard-code data (literal DataFrames, a literal
   result value);
3. strict numbers: every number in a number or text answer appears in the rows
   the queries returned (allowing for rounding, separators and percentages);
4. a chart answer points to a real, non-empty PNG.

Changing these rules is ask-first (AGENTS.md).
"""

from __future__ import annotations

import ast
import bisect
import re
from pathlib import Path
from typing import Iterable, Sequence

import sqlglot
from sqlglot import exp

from slack_talk_to_data.engine import EngineResult

ENGINE_ERROR = "engine_error"
NO_DATA_QUERY = "no_data_query"
UNREADABLE_QUERY = "unreadable_query"
UNKNOWN_TABLE = "unknown_table"
HARDCODED_DATA = "hardcoded_data"
UNBACKED_NUMBER = "unbacked_number"
CHART_MISSING = "chart_missing"

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# Dates and times are not figures: remove them before looking for numbers.
_DATES = re.compile(
    r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?\b"
    r"|\b\d{1,2}/\d{1,2}/\d{2,4}\b"
    r"|\b\d{1,2}:\d{2}(?::\d{2})?\b"
)
_NUMBER = re.compile(
    r"(?<![\w.,])([-−])?\$?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(\s?%)?(?!\w)"
)


def verify(
    result: EngineResult, question: str, known_tables: Sequence[str]
) -> str | None:
    if result.kind == "error":
        return ENGINE_ERROR
    if not result.queries:
        return NO_DATA_QUERY

    known = {t.lower() for t in known_tables}
    for query in result.queries:
        tables = tables_in_sql(query.get("sql", ""))
        if tables is None:
            return UNREADABLE_QUERY
        if not tables:
            return NO_DATA_QUERY
        if not tables <= known:
            return UNKNOWN_TABLE

    if result.code and has_hardcoded_data(result.code):
        return HARDCODED_DATA

    if result.kind == "chart":
        return None if _is_png(result.chart_path) else CHART_MISSING

    if result.value_type in ("number", "string"):
        if unbacked_numbers(result.text, question, result.evidence):
            return UNBACKED_NUMBER
    return None


def tables_in_sql(sql: str) -> set[str] | None:
    """The tables a query reads (CTE names excluded), or None if unreadable."""
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except Exception:
        return None
    if tree is None:
        return None
    ctes = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    return {
        table.name.lower()
        for table in tree.find_all(exp.Table)
        if table.name and table.name.lower() not in ctes
    }


def queried_tables(result: EngineResult, table_order: Sequence[str]) -> list[str]:
    """Tables the answer's queries actually read, in the semantic layer's order."""
    seen: set[str] = set()
    for query in result.queries:
        seen |= tables_in_sql(query.get("sql", "")) or set()
    return [name for name in table_order if name.lower() in seen]


def has_hardcoded_data(code: str) -> bool:
    """Literal numbers fed to DataFrame/Series, or a literal number as the result."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _call_name(node) in {"DataFrame", "Series"}:
            args = list(node.args) + [
                kw.value for kw in node.keywords if kw.arg in (None, "data")
            ]
            if any(_contains_literal_numbers(arg) for arg in args):
                return True
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "result" for t in node.targets)
            and isinstance(node.value, ast.Dict)
        ):
            for key, value in zip(node.value.keys, node.value.values):
                if (
                    isinstance(key, ast.Constant)
                    and key.value == "value"
                    and _is_number_constant(value)
                ):
                    return True
    return False


def unbacked_numbers(text: str, question: str, evidence: Iterable[float]) -> list[str]:
    """Numbers shown in `text` that match nothing the queries returned."""
    pool = sorted(evidence)
    asked = {value for value, _, _, _ in _numbers(question)}
    unbacked = []
    for value, decimals, is_percent, raw in _numbers(text):
        if value in asked or _is_year(raw, value, decimals):
            continue
        candidates = [value, value / 100] if is_percent else [value]
        if not any(_matches(pool, c, decimals, is_percent) for c in candidates):
            unbacked.append(raw)
    return unbacked


def _numbers(text: str) -> list[tuple[float, int, bool, str]]:
    found = []
    for match in _NUMBER.finditer(_DATES.sub(" ", text or "")):
        sign, whole, fraction, percent = match.groups()
        value = float(whole.replace(",", "") + (fraction or ""))
        if sign:
            value = -value
        decimals = len(fraction) - 1 if fraction else 0
        found.append((value, decimals, bool(percent), match.group(0).strip()))
    return found


def _is_year(raw: str, value: float, decimals: int) -> bool:
    return decimals == 0 and raw.isdigit() and len(raw) == 4 and 1900 <= value <= 2100


def _matches(pool: list[float], value: float, decimals: int, scaled: bool) -> bool:
    """True if some evidence rounds to `value` at the shown precision."""
    # A percentage shown as 12.5% may come from 0.125: allow 2 more decimals.
    places = decimals + 2 if scaled and abs(value) < 1 else decimals
    tolerance = 0.5 * 10**-places + 1e-9
    i = bisect.bisect_left(pool, value - tolerance)
    return i < len(pool) and pool[i] <= value + tolerance


def _call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    if isinstance(node.func, ast.Name):
        return node.func.id
    return None


def _contains_literal_numbers(node: ast.AST) -> bool:
    if not isinstance(node, (ast.Dict, ast.List, ast.Tuple, ast.Set)):
        return False
    return any(_is_number_constant(child) for child in ast.walk(node))


def _is_number_constant(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float))
        and not isinstance(node.value, bool)
    )


def _is_png(path: str | None) -> bool:
    if not path:
        return False
    try:
        with Path(path).open("rb") as file:
            return file.read(8) == _PNG_SIGNATURE
    except OSError:
        return False
