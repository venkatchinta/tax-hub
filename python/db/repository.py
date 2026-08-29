"""Data access. All SQL lives here; the API layer never writes raw queries."""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from models.documents import CATEGORY_FOR_DOC_TYPE
from models.profile import TaxProfile


# ---- tax years ---------------------------------------------------------

def upsert_tax_year(conn: sqlite3.Connection, year: int, profile: TaxProfile) -> None:
    conn.execute(
        "INSERT INTO tax_years(year, profile_json) VALUES (?, ?) "
        "ON CONFLICT(year) DO UPDATE SET profile_json = excluded.profile_json, "
        "updated_at = datetime('now')",
        (year, profile.model_dump_json()),
    )
    conn.commit()


def get_profile(conn: sqlite3.Connection, year: int) -> TaxProfile | None:
    row = conn.execute("SELECT profile_json FROM tax_years WHERE year = ?", (year,)).fetchone()
    return TaxProfile.model_validate_json(row["profile_json"]) if row else None


def list_years(conn: sqlite3.Connection) -> list[int]:
    return [r["year"] for r in conn.execute("SELECT year FROM tax_years ORDER BY year DESC")]


# ---- documents ---------------------------------------------------------

def find_by_hash(conn: sqlite3.Connection, file_hash: str) -> dict | None:
    row = conn.execute("SELECT * FROM documents WHERE file_hash = ?", (file_hash,)).fetchone()
    return dict(row) if row else None


def insert_document(conn: sqlite3.Connection, **fields: Any) -> int:
    keys = ", ".join(fields)
    marks = ", ".join("?" for _ in fields)
    cur = conn.execute(f"INSERT INTO documents ({keys}) VALUES ({marks})", tuple(fields.values()))
    conn.commit()
    return int(cur.lastrowid)


def get_document(conn: sqlite3.Connection, doc_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    if not row:
        return None
    doc = dict(row)
    doc["extracted"] = json.loads(doc["extracted_json"]) if doc["extracted_json"] else {}
    return doc


def list_documents(conn: sqlite3.Connection, year: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, tax_year, doc_type, source, original_filename, status, "
        "extraction_confidence, verification_notes, verified_at, created_at "
        "FROM documents WHERE tax_year = ? ORDER BY created_at DESC",
        (year,),
    ).fetchall()
    return [dict(r) for r in rows]


def update_document(conn: sqlite3.Connection, doc_id: int, **fields: Any) -> None:
    if not fields:
        return
    assignments = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE documents SET {assignments} WHERE id = ?", (*fields.values(), doc_id))
    conn.commit()


def delete_document(conn: sqlite3.Connection, doc_id: int) -> None:
    conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
    conn.commit()


def prior_year_fields(conn: sqlite3.Connection, year: int, doc_type: str, source: str | None) -> dict | None:
    """Verified fields from the same doc type and issuer last year, for YoY checks."""
    row = conn.execute(
        "SELECT extracted_json FROM documents "
        "WHERE tax_year = ? AND doc_type = ? AND status = 'verified' "
        "AND (? IS NULL OR source = ?) ORDER BY verified_at DESC LIMIT 1",
        (year - 1, doc_type, source, source),
    ).fetchone()
    return json.loads(row["extracted_json"]) if row and row["extracted_json"] else None


# ---- checklist ---------------------------------------------------------

def replace_checklist(conn: sqlite3.Connection, year: int, items: list[dict]) -> None:
    """Regenerate the checklist, preserving links to already-received documents."""
    existing = {
        (r["doc_type"], r["expected_source"]): (r["document_id"], r["status"], r["notes"])
        for r in conn.execute(
            "SELECT doc_type, expected_source, document_id, status, notes "
            "FROM checklist_items WHERE tax_year = ?",
            (year,),
        )
    }
    conn.execute("DELETE FROM checklist_items WHERE tax_year = ?", (year,))
    for order, item in enumerate(items):
        key = (item["doc_type"], item.get("expected_source"))
        doc_id, status, notes = existing.get(key, (None, "expected", None))
        conn.execute(
            "INSERT INTO checklist_items(tax_year, category, doc_type, expected_source, "
            "label, status, document_id, notes, sort_order) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                year,
                item["category"],
                item["doc_type"],
                item.get("expected_source"),
                item["label"],
                status,
                doc_id,
                notes,
                order,
            ),
        )
    conn.commit()


def list_checklist(conn: sqlite3.Connection, year: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM checklist_items WHERE tax_year = ? ORDER BY sort_order", (year,)
    ).fetchall()
    return [dict(r) for r in rows]


def match_checklist_item(conn: sqlite3.Connection, year: int, doc_id: int, doc_type: str, source: str | None) -> int | None:
    """Link a document to its expected checklist row. Exact issuer match wins."""
    candidates = conn.execute(
        "SELECT id, expected_source FROM checklist_items "
        "WHERE tax_year = ? AND doc_type = ? AND document_id IS NULL",
        (year, doc_type),
    ).fetchall()
    if not candidates:
        return None

    chosen = candidates[0]["id"]
    if source:
        needle = source.lower()
        for c in candidates:
            expected = (c["expected_source"] or "").lower()
            if expected and (expected in needle or needle in expected):
                chosen = c["id"]
                break

    conn.execute(
        "UPDATE checklist_items SET document_id = ?, status = 'received' WHERE id = ?",
        (doc_id, chosen),
    )
    conn.commit()
    return chosen


def set_checklist_status_for_document(conn: sqlite3.Connection, doc_id: int, status: str) -> None:
    conn.execute("UPDATE checklist_items SET status = ? WHERE document_id = ?", (status, doc_id))
    conn.commit()


def unlink_document(conn: sqlite3.Connection, doc_id: int) -> None:
    conn.execute(
        "UPDATE checklist_items SET document_id = NULL, status = 'expected' WHERE document_id = ?",
        (doc_id,),
    )
    conn.commit()


def readiness(conn: sqlite3.Connection, year: int) -> dict:
    items = list_checklist(conn, year)
    expected = [i for i in items if i["status"] != "not_expected"]
    verified = [i for i in expected if i["status"] == "verified"]
    received = [i for i in expected if i["status"] in ("received", "verified")]
    pct = round(100 * len(verified) / len(expected)) if expected else 0
    return {
        "expected": len(expected),
        "received": len(received),
        "verified": len(verified),
        "outstanding": len(expected) - len(received),
        "readiness_pct": pct,
    }


def category_for(doc_type: str) -> str:
    return CATEGORY_FOR_DOC_TYPE.get(doc_type, "other")
