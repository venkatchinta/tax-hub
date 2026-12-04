"""Year snapshots.

A snapshot is a flat, comparable picture of one tax year: what was on each
document, what the rental totals came to, what crypto did. Year-over-year checks
compare snapshots rather than re-deriving figures from documents, so editing an
old document does not silently change what last year "said" during a comparison.

Snapshots are built from verified data only. An unverified figure is not yet a
fact about the year.
"""
from __future__ import annotations

import json
import sqlite3

from models import schedule_e

# The fields worth watching year over year. Everything else is noise.
TRACKED_FIELDS = {
    "tax_return_federal": ["adjusted_gross_income", "taxable_income", "total_tax", "refund_amount", "amount_owed"],
    "tax_return_state": ["adjusted_gross_income", "total_tax", "refund_amount", "amount_owed"],
    "irs_transcript": ["adjusted_gross_income", "total_tax", "account_balance"],
    "W-2": ["wages_box1", "federal_tax_withheld_box2", "social_security_wages_box3",
            "medicare_wages_box5", "state_wages_box16"],
    "1098": ["mortgage_interest_box1", "outstanding_principal_box2", "property_taxes_paid"],
    "1099-INT": ["interest_income_box1", "tax_exempt_interest_box8"],
    "1099-DIV": ["total_ordinary_dividends_box1a", "qualified_dividends_box1b",
                 "total_capital_gain_dist_box2a"],
    "1099-B": ["short_term_proceeds", "long_term_proceeds",
               "short_term_cost_basis", "long_term_cost_basis"],
    "1099-DA": ["short_term_proceeds", "long_term_proceeds",
                "short_term_cost_basis", "long_term_cost_basis"],
    "1099-NEC": ["nonemployee_compensation_box1"],
    "1099-R": ["gross_distribution_box1", "taxable_amount_box2a"],
    "K-1": ["ordinary_business_income", "rental_real_estate_income", "qbi_income_box20_z"],
    "5498-SA": ["total_contributions_box3", "fair_market_value_box5"],
    "1099-SA": ["gross_distribution_box1"],
    "1098-E": ["student_loan_interest_box1"],
    "property_tax_statement": ["total_tax_paid"],
    "insurance_statement": ["total_premium_paid"],
    "hoa_statement": ["total_paid"],
    "charitable_receipt": ["donation_amount"],
}


def build(conn: sqlite3.Connection, tax_year: int) -> dict:
    """Assemble the snapshot for a year. Reads only; nothing is written."""
    return {
        "tax_year": tax_year,
        "documents": _documents(conn, tax_year),
        "rental": _rental(conn, tax_year),
        "crypto": _crypto(conn, tax_year),
        "checklist": _checklist(conn, tax_year),
    }


def _documents(conn: sqlite3.Connection, tax_year: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, doc_type, source, status, extracted_json FROM documents "
        "WHERE tax_year = ? AND status = 'verified'",
        (tax_year,),
    ).fetchall()

    out = []
    for row in rows:
        try:
            fields = json.loads(row["extracted_json"] or "{}")
        except (TypeError, ValueError):
            fields = {}
        tracked = {
            key: fields.get(key)
            for key in TRACKED_FIELDS.get(row["doc_type"], [])
            if isinstance(fields.get(key), (int, float))
        }
        out.append({
            "id": row["id"],
            "doc_type": row["doc_type"],
            "source": row["source"],
            "fields": tracked,
        })
    return out


def _rental(conn: sqlite3.Connection, tax_year: int) -> dict:
    properties = [
        dict(r)
        for r in conn.execute(
            "SELECT id, label FROM properties WHERE tax_year = ?", (tax_year,)
        )
    ]

    by_property = {}
    for prop in properties:
        rows = conn.execute(
            "SELECT category, COUNT(*) n, SUM(amount) total FROM transactions "
            "WHERE tax_year = ? AND property_id = ? AND user_verified = 1 AND excluded = 0 "
            "GROUP BY category",
            (tax_year, prop["id"]),
        ).fetchall()
        categories = {
            r["category"]: {"count": r["n"], "total": round(r["total"] or 0, 2)}
            for r in rows
        }
        deductible = sum(
            entry["total"]
            for code, entry in categories.items()
            if schedule_e.counts_toward_schedule_e(code)
        )
        by_property[prop["label"]] = {
            "property_id": prop["id"],
            "categories": categories,
            "total_deductible": round(deductible, 2),
            "capital_improvements": categories.get(
                "capital_improvement", {"count": 0, "total": 0.0}
            )["total"],
        }

    unverified = conn.execute(
        "SELECT COUNT(*) c FROM transactions WHERE tax_year = ? AND user_verified = 0 "
        "AND excluded = 0",
        (tax_year,),
    ).fetchone()["c"]

    return {"properties": by_property, "unverified_transactions": unverified}


def _crypto(conn: sqlite3.Connection, tax_year: int) -> dict:
    disposals = conn.execute(
        "SELECT term, COUNT(*) n, SUM(proceeds_usd) proceeds, SUM(gain_loss_usd) gain "
        "FROM crypto_disposals WHERE tax_year = ? GROUP BY term",
        (tax_year,),
    ).fetchall()

    terms = {r["term"]: {"count": r["n"], "proceeds": round(r["proceeds"] or 0, 2),
                         "gain": round(r["gain"] or 0, 2)} for r in disposals}

    income = conn.execute(
        "SELECT COALESCE(SUM(usd_value), 0) total, COUNT(*) n FROM crypto_transactions "
        "WHERE tax_year = ? AND kind = 'income'",
        (tax_year,),
    ).fetchone()

    return {
        "short_term": terms.get("short", {"count": 0, "proceeds": 0.0, "gain": 0.0}),
        "long_term": terms.get("long", {"count": 0, "proceeds": 0.0, "gain": 0.0}),
        "income_total": round(income["total"], 2),
        "income_count": income["n"],
    }


def _checklist(conn: sqlite3.Connection, tax_year: int) -> list[dict]:
    return [
        {
            "doc_type": r["doc_type"],
            "expected_source": r["expected_source"],
            "label": r["label"],
            "status": r["status"],
            "category": r["category"],
        }
        for r in conn.execute(
            "SELECT doc_type, expected_source, label, status, category "
            "FROM checklist_items WHERE tax_year = ?",
            (tax_year,),
        )
    ]


# ---- persistence -------------------------------------------------------

def save(conn: sqlite3.Connection, tax_year: int) -> dict:
    """Freeze the current state of a year as its snapshot of record."""
    payload = build(conn, tax_year)
    conn.execute(
        "UPDATE year_snapshots SET is_current = 0 WHERE tax_year = ?", (tax_year,)
    )
    conn.execute(
        "INSERT INTO year_snapshots(tax_year, payload_json, document_count, is_current) "
        "VALUES (?,?,?,1)",
        (tax_year, json.dumps(payload), len(payload["documents"])),
    )
    conn.commit()
    return payload


def load(conn: sqlite3.Connection, tax_year: int) -> dict | None:
    """The saved snapshot for a year, or a live one if none was ever saved.

    Falling back to live data means the first year you use the app still gets
    year-over-year checks the following year without a manual setup step.
    """
    row = conn.execute(
        "SELECT payload_json FROM year_snapshots WHERE tax_year = ? AND is_current = 1 "
        "ORDER BY taken_at DESC LIMIT 1",
        (tax_year,),
    ).fetchone()
    if row:
        try:
            return json.loads(row["payload_json"])
        except ValueError:
            pass

    exists = conn.execute("SELECT 1 FROM tax_years WHERE year = ?", (tax_year,)).fetchone()
    return build(conn, tax_year) if exists else None


def list_snapshots(conn: sqlite3.Connection) -> list[dict]:
    return [
        dict(r)
        for r in conn.execute(
            "SELECT id, tax_year, taken_at, document_count, is_current FROM year_snapshots "
            "ORDER BY tax_year DESC, taken_at DESC"
        )
    ]


def find_document(snapshot: dict, doc_type: str, source: str | None) -> dict | None:
    """Match a document across years by type and issuer.

    When both years name an issuer and the names do not agree, these are
    different accounts and must not be compared — changing jobs is not an
    anomaly, and reporting it as one teaches people to ignore the list.
    Falling back to a lone candidate only happens when an issuer is unknown.
    """
    candidates = [d for d in snapshot.get("documents", []) if d["doc_type"] == doc_type]
    if not candidates:
        return None

    if source:
        needle = source.lower()
        for candidate in candidates:
            existing = (candidate.get("source") or "").lower()
            if existing and (existing in needle or needle in existing):
                return candidate
        if all((c.get("source") or "").strip() for c in candidates):
            return None  # every candidate names a different issuer

    return candidates[0] if len(candidates) == 1 else None
