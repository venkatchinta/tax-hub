"""Rental expense orchestration.

Categorization runs in three tiers, cheapest and most certain first:

    1. rules       — the user's own standing corrections. Exact, free, final.
    2. similarity  — nearest verified neighbours via sqlite-vec (optional).
    3. model       — llama3.2 batch classification.

Every tier produces a *suggestion*. Nothing counts toward a Schedule E total
until the user verifies it.
"""
from __future__ import annotations

import hashlib
import logging
import sqlite3
from pathlib import Path

import csv_import
import rules as rules_engine
from classifiers import transaction_classifier
from embeddings.service import EmbeddingService
from models import schedule_e

log = logging.getLogger(__name__)


# ---- properties --------------------------------------------------------

def ensure_properties(conn: sqlite3.Connection, tax_year: int, labels: list[str]) -> list[dict]:
    for label in labels:
        conn.execute(
            "INSERT OR IGNORE INTO properties(tax_year, label) VALUES (?, ?)", (tax_year, label)
        )
    conn.commit()
    return list_properties(conn, tax_year)


def list_properties(conn: sqlite3.Connection, tax_year: int) -> list[dict]:
    return [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM properties WHERE tax_year = ? ORDER BY label", (tax_year,)
        )
    ]


# ---- import ------------------------------------------------------------

def preview_csv(content: str) -> dict:
    """Parse without saving, so the user can confirm the mapping first."""
    expenses_positive = csv_import.guess_sign_convention(content)
    rows, mapping, problems = csv_import.read_rows(content, expenses_are_positive=expenses_positive)
    expenses = [r for r in rows if not r["is_income"]]
    return {
        "mapping": mapping,
        "expenses_are_positive": expenses_positive,
        "total_rows": len(rows),
        "expense_rows": len(expenses),
        "income_or_transfer_rows": len(rows) - len(expenses),
        "problems": problems[:20],
        "sample": expenses[:10],
    }


def import_csv(
    conn: sqlite3.Connection,
    data_root: Path,
    tax_year: int,
    property_id: int | None,
    content: str,
    filename: str,
    mapping: dict | None = None,
    expenses_are_positive: bool | None = None,
    include_income: bool = False,
) -> dict:
    """Import a CSV, skipping rows already present under the same dedupe key."""
    if expenses_are_positive is None:
        expenses_are_positive = csv_import.guess_sign_convention(content, mapping)

    rows, mapping, problems = csv_import.read_rows(content, mapping, expenses_are_positive)
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()

    archive = data_root / "years" / str(tax_year) / "03_Rental"
    if property_id:
        row = conn.execute("SELECT label FROM properties WHERE id = ?", (property_id,)).fetchone()
        if row:
            archive = archive / row["label"]
    archive = archive / "Expenses" / "imports"
    archive.mkdir(parents=True, exist_ok=True)
    (archive / filename).write_text(content, encoding="utf-8")

    cur = conn.execute(
        "INSERT INTO expense_imports(tax_year, property_id, source_file, file_hash, "
        "row_count, column_mapping) VALUES (?,?,?,?,?,?)",
        (tax_year, property_id, filename, digest, len(rows), str(mapping)),
    )
    import_id = int(cur.lastrowid)

    imported, skipped = 0, 0
    for row in rows:
        if row["is_income"] and not include_income:
            skipped += 1
            continue
        exists = conn.execute(
            "SELECT id FROM transactions WHERE tax_year = ? AND dedupe_key = ?",
            (tax_year, row["dedupe_key"]),
        ).fetchone()
        if exists:
            skipped += 1
            continue

        conn.execute(
            "INSERT INTO transactions(tax_year, property_id, transaction_date, amount, "
            "description, vendor, source_file, import_id, dedupe_key, entry_method, "
            "category, needs_review) VALUES (?,?,?,?,?,?,?,?,?,'csv','unclear_needs_review',1)",
            (
                tax_year, property_id, row["transaction_date"], row["amount"],
                row["description"], row["vendor"], filename, import_id, row["dedupe_key"],
            ),
        )
        imported += 1

    conn.execute(
        "UPDATE expense_imports SET imported_count = ?, skipped_count = ? WHERE id = ?",
        (imported, skipped, import_id),
    )
    conn.commit()

    return {
        "import_id": import_id,
        "imported": imported,
        "skipped": skipped,
        "problems": problems[:20],
        "mapping": mapping,
    }


def add_manual_transaction(
    conn: sqlite3.Connection,
    tax_year: int,
    property_id: int | None,
    date: str,
    amount: float,
    description: str,
    category: str | None = None,
    sub_label: str | None = None,
    notes: str | None = None,
) -> int:
    """Cash payments, mileage, anything without a CSV row."""
    if category and not schedule_e.is_valid(category):
        raise ValueError(f"Unknown category: {category}")

    verified = 1 if category else 0
    cur = conn.execute(
        "INSERT INTO transactions(tax_year, property_id, transaction_date, amount, description, "
        "vendor, category, sub_label, notes, entry_method, needs_review, user_verified, "
        "verified_at, category_confidence, suggestion_source) "
        "VALUES (?,?,?,?,?,?,?,?,?,'manual',?,?,?,?,?)",
        (
            tax_year, property_id, date, abs(amount), description,
            csv_import.clean_vendor(description),
            category or "unclear_needs_review", sub_label, notes,
            0 if category else 1, verified,
            "now" if category else None,
            1.0 if category else None,
            "manual" if category else None,
        ),
    )
    conn.commit()
    txn_id = int(cur.lastrowid)
    if category:
        conn.execute(
            "UPDATE transactions SET verified_at = datetime('now') WHERE id = ?", (txn_id,)
        )
        conn.commit()
        _embed(conn, txn_id)
    return txn_id


# ---- categorization ----------------------------------------------------

def categorize_pending(conn: sqlite3.Connection, tax_year: int, limit: int = 500) -> dict:
    """Run the three-tier categorization over everything not yet verified."""
    pending = [
        dict(r)
        for r in conn.execute(
            "SELECT id, description, vendor, amount, property_id FROM transactions "
            "WHERE tax_year = ? AND user_verified = 0 AND excluded = 0 "
            "ORDER BY id LIMIT ?",
            (tax_year, limit),
        )
    ]
    if not pending:
        return {"processed": 0, "by_source": {}}

    active_rules = rules_engine.list_rules(conn, tax_year)
    embeddings = EmbeddingService(conn)
    counts = {"rule": 0, "similarity": 0, "llm": 0}
    needs_model: list[dict] = []

    for txn in pending:
        hit = rules_engine.apply_rules(
            active_rules, txn["description"], txn["vendor"], txn["property_id"]
        )
        if hit:
            _write_suggestion(conn, txn["id"], hit, needs_review=0)
            rules_engine.record_application(conn, hit["applied_rule_id"])
            counts["rule"] += 1
            continue

        if embeddings.enabled():
            suggestion = embeddings.suggest_category(txn["description"], txn["amount"])
            if suggestion:
                _write_suggestion(
                    conn,
                    txn["id"],
                    {
                        "category": suggestion["category"],
                        "sub_label": None,
                        "confidence": suggestion["confidence"],
                        "suggestion_source": "similarity",
                        "applied_rule_id": None,
                    },
                    needs_review=1,  # a neighbour match is a suggestion, never a verdict
                )
                counts["similarity"] += 1
                continue

        needs_model.append(txn)

    if needs_model:
        for result in transaction_classifier.classify_batch(needs_model):
            _write_suggestion(
                conn,
                result["id"],
                {
                    "category": result["category"],
                    "sub_label": result["sub_label"],
                    "confidence": result["confidence"],
                    "suggestion_source": "llm",
                    "applied_rule_id": None,
                },
                needs_review=result["needs_review"],
            )
            counts["llm"] += 1

    return {"processed": len(pending), "by_source": counts}


def _write_suggestion(conn: sqlite3.Connection, txn_id: int, suggestion: dict, needs_review: int) -> None:
    conn.execute(
        "UPDATE transactions SET category = ?, sub_label = ?, category_confidence = ?, "
        "suggestion_source = ?, applied_rule_id = ?, needs_review = ? "
        "WHERE id = ? AND user_verified = 0",
        (
            suggestion["category"], suggestion.get("sub_label"), suggestion["confidence"],
            suggestion["suggestion_source"], suggestion.get("applied_rule_id"),
            needs_review, txn_id,
        ),
    )
    conn.commit()


# ---- verification ------------------------------------------------------

def verify(
    conn: sqlite3.Connection,
    txn_id: int,
    category: str,
    sub_label: str | None = None,
    notes: str | None = None,
    excluded: bool = False,
) -> dict:
    """Confirm a transaction's category. This is what makes it count."""
    if not schedule_e.is_valid(category):
        raise ValueError(f"Unknown category: {category}")
    if category == "other" and not (sub_label or "").strip():
        raise ValueError("Category 'other' needs a short label describing the expense.")

    before = conn.execute(
        "SELECT category, vendor, description FROM transactions WHERE id = ?", (txn_id,)
    ).fetchone()
    if not before:
        raise ValueError(f"Transaction {txn_id} not found")

    conn.execute(
        "UPDATE transactions SET category = ?, sub_label = ?, notes = COALESCE(?, notes), "
        "user_verified = 1, needs_review = 0, excluded = ?, verified_at = datetime('now') "
        "WHERE id = ?",
        (category, sub_label, notes, 1 if excluded else 0, txn_id),
    )
    conn.commit()
    _embed(conn, txn_id)

    corrected = before["category"] != category
    suggestion = (
        rules_engine.suggest_rule_from_correction(before["vendor"], before["description"], category)
        if corrected
        else None
    )
    if suggestion:
        suggestion["would_affect"] = rules_engine.count_matching(
            conn,
            conn.execute("SELECT tax_year FROM transactions WHERE id = ?", (txn_id,)).fetchone()["tax_year"],
            suggestion["match_value"],
        )

    return {"transaction": get_transaction(conn, txn_id), "rule_suggestion": suggestion}


def verify_bulk(conn: sqlite3.Connection, ids: list[int], category: str, sub_label: str | None = None) -> int:
    if not schedule_e.is_valid(category):
        raise ValueError(f"Unknown category: {category}")
    if category == "other" and not (sub_label or "").strip():
        raise ValueError("Category 'other' needs a short label describing the expense.")

    for txn_id in ids:
        conn.execute(
            "UPDATE transactions SET category = ?, sub_label = ?, user_verified = 1, "
            "needs_review = 0, verified_at = datetime('now') WHERE id = ?",
            (category, sub_label, txn_id),
        )
    conn.commit()
    for txn_id in ids:
        _embed(conn, txn_id)
    return len(ids)


def _embed(conn: sqlite3.Connection, txn_id: int) -> None:
    """Feed a verified transaction back into the neighbour pool."""
    embeddings = EmbeddingService(conn)
    if not embeddings.enabled():
        return
    row = conn.execute(
        "SELECT description, vendor, amount, category FROM transactions WHERE id = ?", (txn_id,)
    ).fetchone()
    if not row:
        return
    try:
        embeddings.upsert_transaction(
            txn_id,
            embeddings.transaction_text(
                row["vendor"] or row["description"], row["amount"], row["category"]
            ),
        )
    except Exception as exc:
        log.warning("could not embed transaction %s: %s", txn_id, exc)


# ---- reads -------------------------------------------------------------

def get_transaction(conn: sqlite3.Connection, txn_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM transactions WHERE id = ?", (txn_id,)).fetchone()
    if not row:
        return None
    txn = dict(row)
    txn["category_label"] = schedule_e.label(txn["category"] or "")
    txn["receipts"] = [
        dict(r)
        for r in conn.execute(
            "SELECT id, original_filename, amount, receipt_date FROM receipts WHERE transaction_id = ?",
            (txn_id,),
        )
    ]
    return txn


def list_transactions(
    conn: sqlite3.Connection,
    tax_year: int,
    property_id: int | None = None,
    category: str | None = None,
    needs_review: bool | None = None,
    search: str | None = None,
    limit: int = 500,
    offset: int = 0,
) -> dict:
    where = ["tax_year = ?"]
    params: list = [tax_year]

    if property_id is not None:
        where.append("property_id = ?")
        params.append(property_id)
    if category:
        where.append("category = ?")
        params.append(category)
    if needs_review is not None:
        where.append("needs_review = ?")
        params.append(1 if needs_review else 0)
    if search:
        where.append("(description LIKE ? OR vendor LIKE ?)")
        params += [f"%{search}%", f"%{search}%"]

    clause = " AND ".join(where)
    total = conn.execute(
        f"SELECT COUNT(*) c FROM transactions WHERE {clause}", params
    ).fetchone()["c"]

    rows = conn.execute(
        f"SELECT * FROM transactions WHERE {clause} "
        "ORDER BY needs_review DESC, transaction_date DESC, id DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    ).fetchall()

    transactions = []
    for row in rows:
        txn = dict(row)
        txn["category_label"] = schedule_e.label(txn["category"] or "")
        transactions.append(txn)

    return {"transactions": transactions, "total": total}


def schedule_e_summary(conn: sqlite3.Connection, tax_year: int, property_id: int | None = None) -> dict:
    """Per-category totals. Only verified, non-excluded transactions count."""
    where = ["tax_year = ?", "user_verified = 1", "excluded = 0"]
    params: list = [tax_year]
    if property_id is not None:
        where.append("property_id = ?")
        params.append(property_id)
    clause = " AND ".join(where)

    rows = conn.execute(
        f"SELECT category, COUNT(*) n, SUM(amount) total FROM transactions "
        f"WHERE {clause} GROUP BY category",
        params,
    ).fetchall()
    totals = {r["category"]: {"count": r["n"], "total": round(r["total"] or 0, 2)} for r in rows}

    lines = []
    deductible = 0.0
    for category in schedule_e.CATEGORIES:
        entry = totals.get(category.code, {"count": 0, "total": 0.0})
        if category.counts_toward_schedule_e:
            deductible += entry["total"]
        lines.append({
            "code": category.code,
            "line": category.line,
            "label": category.label,
            "count": entry["count"],
            "total": entry["total"],
            "counts_toward_schedule_e": category.counts_toward_schedule_e,
        })

    pending = conn.execute(
        f"SELECT COUNT(*) c, SUM(amount) t FROM transactions WHERE tax_year = ? "
        f"{'AND property_id = ?' if property_id is not None else ''} "
        "AND user_verified = 0 AND excluded = 0",
        params[:2] if property_id is not None else params[:1],
    ).fetchone()

    capital = totals.get("capital_improvement", {"count": 0, "total": 0.0})

    return {
        "tax_year": tax_year,
        "property_id": property_id,
        "lines": lines,
        "total_deductible": round(deductible, 2),
        "capital_improvements": capital,
        "unverified": {"count": pending["c"] or 0, "total": round(pending["t"] or 0, 2)},
        "complete": (pending["c"] or 0) == 0,
    }


def capital_improvements(conn: sqlite3.Connection, tax_year: int, property_id: int | None = None) -> list[dict]:
    """Improvements are logged for the depreciation schedule, not deducted here."""
    where = ["tax_year = ?", "category = 'capital_improvement'"]
    params: list = [tax_year]
    if property_id is not None:
        where.append("property_id = ?")
        params.append(property_id)
    rows = conn.execute(
        f"SELECT id, transaction_date, vendor, description, amount, user_verified, notes "
        f"FROM transactions WHERE {' AND '.join(where)} ORDER BY transaction_date",
        params,
    ).fetchall()
    return [dict(r) for r in rows]
