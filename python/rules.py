"""Standing rules learned from the user's corrections.

Rules run before any model does. They are exact, ordered, and auditable — if a
rule assigns a category, the user can see which rule and why.
"""
from __future__ import annotations

import logging
import re
import sqlite3

from models import schedule_e

log = logging.getLogger(__name__)


def list_rules(conn: sqlite3.Connection, tax_year: int | None = None) -> list[dict]:
    sql = "SELECT * FROM expense_rules WHERE active = 1"
    params: tuple = ()
    if tax_year is not None:
        sql += " AND (tax_year IS NULL OR tax_year = ?)"
        params = (tax_year,)
    sql += " ORDER BY priority, id"
    return [dict(r) for r in conn.execute(sql, params)]


def create_rule(
    conn: sqlite3.Connection,
    match_value: str,
    category: str,
    match_type: str = "contains",
    sub_label: str | None = None,
    tax_year: int | None = None,
    property_id: int | None = None,
    priority: int = 100,
) -> int:
    if not schedule_e.is_valid(category):
        raise ValueError(f"Unknown category: {category}")
    if match_type not in ("contains", "equals", "regex"):
        raise ValueError(f"Unknown match type: {match_type}")
    if match_type == "regex":
        try:
            re.compile(match_value)
        except re.error as exc:
            raise ValueError(f"Invalid pattern: {exc}") from exc
    if not match_value.strip():
        raise ValueError("A rule needs something to match on.")

    cur = conn.execute(
        "INSERT INTO expense_rules(tax_year, property_id, match_type, match_value, "
        "category, sub_label, priority) VALUES (?,?,?,?,?,?,?)",
        (tax_year, property_id, match_type, match_value.strip(), category, sub_label, priority),
    )
    conn.commit()
    return int(cur.lastrowid)


def delete_rule(conn: sqlite3.Connection, rule_id: int) -> None:
    conn.execute("UPDATE expense_rules SET active = 0 WHERE id = ?", (rule_id,))
    conn.commit()


def _matches(rule: dict, text: str) -> bool:
    needle = rule["match_value"].lower()
    haystack = text.lower()
    if rule["match_type"] == "equals":
        return haystack.strip() == needle
    if rule["match_type"] == "regex":
        try:
            return bool(re.search(rule["match_value"], text, re.IGNORECASE))
        except re.error:
            log.warning("rule %s has an invalid pattern; skipping", rule["id"])
            return False
    return needle in haystack


def apply_rules(rules: list[dict], description: str, vendor: str | None, property_id: int | None) -> dict | None:
    """First matching rule wins. Rules are pre-sorted by priority."""
    text = f"{vendor or ''} {description or ''}".strip()
    for rule in rules:
        if rule["property_id"] and rule["property_id"] != property_id:
            continue
        if _matches(rule, text):
            return {
                "category": rule["category"],
                "sub_label": rule["sub_label"],
                "confidence": 1.0,
                "suggestion_source": "rule",
                "applied_rule_id": rule["id"],
            }
    return None


def record_application(conn: sqlite3.Connection, rule_id: int) -> None:
    conn.execute(
        "UPDATE expense_rules SET times_applied = times_applied + 1 WHERE id = ?", (rule_id,)
    )
    conn.commit()


def suggest_rule_from_correction(vendor: str | None, description: str, category: str) -> dict | None:
    """Propose a rule after the user corrects a transaction.

    Returns a suggestion for the user to accept or dismiss. It is never applied
    on its own — a rule the user did not agree to would silently miscategorize
    everything that matches it.
    """
    candidate = (vendor or description or "").strip()
    if len(candidate) < 4:
        return None
    if category in ("unclear_needs_review", "depreciation"):
        return None
    return {
        "match_type": "contains",
        "match_value": candidate,
        "category": category,
        "preview": f'Always categorize "{candidate}" as {schedule_e.label(category)}',
    }


def count_matching(conn: sqlite3.Connection, tax_year: int, match_value: str, match_type: str = "contains") -> int:
    """How many existing transactions a proposed rule would affect."""
    rule = {"match_type": match_type, "match_value": match_value, "property_id": None, "id": 0}
    rows = conn.execute(
        "SELECT description, vendor FROM transactions WHERE tax_year = ?", (tax_year,)
    ).fetchall()
    return sum(1 for r in rows if _matches(rule, f"{r['vendor'] or ''} {r['description'] or ''}"))
