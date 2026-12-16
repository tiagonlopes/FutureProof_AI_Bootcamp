"""The semantic layer as the LLM check sees it, and the join-path rule.

Built once in Setup from the datasets it already loaded: no new file reads,
and never any connection details.
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

# Join paths from the semantic layer: payments has no user_id and reaches a
# user (and anything keyed by user_id) only through subscriptions.
# sessions, subscriptions and trials join on user_id directly.
_PAYMENTS = "payments"
_BRIDGE = "subscriptions"
_NEEDS_BRIDGE_WITH_PAYMENTS = frozenset({"users", "sessions", "trials"})


def build_semantic_summary(datasets: Iterable[Any]) -> str:
    """Tables, descriptions (with measures and join notes) and columns."""
    parts = []
    for df in datasets:
        schema = df.schema
        lines = [f"## Table: {schema.name}", f"Description: {schema.description or ''}"]
        lines.append("Columns:")
        for column in schema.columns or []:
            lines.append(f"- {column.name} ({column.type}): {column.description or ''}")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def add_join_tables(tables: Iterable[str], table_order: Sequence[str]) -> list[str]:
    """Add the bridge tables the join paths need; keep the order of `table_order`."""
    selected = set(tables)
    if _PAYMENTS in selected and selected & _NEEDS_BRIDGE_WITH_PAYMENTS:
        selected.add(_BRIDGE)
    return [name for name in table_order if name in selected]
