"""Receipt ingest and linking.

Receipts are read with the same text-then-vision path as tax documents, then
matched to transactions on amount and date proximity. Matching is deterministic
and produces suggestions only — the user confirms every link.
"""
from __future__ import annotations

import logging
import re
import shutil
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

import ollama_client as ollama
from extractors import pdf_text
from pipeline import file_hash
from security import auth, vault

log = logging.getLogger(__name__)

AMOUNT_TOLERANCE = 0.02      # cents of rounding drift
DATE_WINDOW_DAYS = 5         # a card posts a few days after the receipt

AMOUNT_RE = re.compile(r"(?:total|amount due|amount|balance)[^\d$]{0,12}\$?\s*([\d,]+\.\d{2})", re.I)
FALLBACK_AMOUNT_RE = re.compile(r"\$\s*([\d,]+\.\d{2})")
DATE_RE = re.compile(r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})\b")

OCR_PROMPT = (
    "Transcribe this receipt. Include the merchant name, the date, every line item, "
    "and the total. Output the transcription only."
)


def _read(path: Path) -> str:
    text = pdf_text.extract_text(path)
    if not pdf_text.needs_vision(text):
        return text
    images = pdf_text.render_pages(path, max_pages=2)
    chunks = []
    vision_model = ollama.active_model("vision") or ollama.MODEL_VISION
    for image in images:
        try:
            chunks.append(ollama.generate(vision_model, OCR_PROMPT, images=[image], timeout=300.0))
        except ollama.OllamaError as exc:
            log.warning("receipt OCR failed: %s", exc)
    return "\n".join(chunks).strip()


def parse_amount(text: str) -> float | None:
    """Prefer a labelled total; otherwise take the largest dollar figure."""
    matches = AMOUNT_RE.findall(text)
    if matches:
        try:
            return float(matches[-1].replace(",", ""))
        except ValueError:
            pass
    candidates = [float(m.replace(",", "")) for m in FALLBACK_AMOUNT_RE.findall(text)]
    return max(candidates) if candidates else None


def parse_date(text: str) -> str | None:
    for raw in DATE_RE.findall(text):
        for fmt in ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d", "%m-%d-%Y", "%m-%d-%y"):
            try:
                parsed = datetime.strptime(raw, fmt).date()
                if date(1990, 1, 1) <= parsed <= date.today() + timedelta(days=1):
                    return parsed.isoformat()
            except ValueError:
                continue
    return None


def parse_vendor(text: str) -> str | None:
    """The merchant name is nearly always the first non-empty line."""
    for line in text.splitlines():
        cleaned = line.strip()
        if len(cleaned) >= 3 and not cleaned.startswith("$") and not cleaned[0].isdigit():
            return cleaned[:80]
    return None


def ingest(
    conn: sqlite3.Connection,
    data_root: Path,
    tax_year: int,
    property_id: int | None,
    staged_file: Path,
    original_filename: str,
) -> dict:
    digest = file_hash(staged_file)
    existing = conn.execute("SELECT id FROM receipts WHERE file_hash = ?", (digest,)).fetchone()
    if existing:
        staged_file.unlink(missing_ok=True)
        return {**get(conn, existing["id"]), "already_ingested": True}

    folder = data_root / "years" / str(tax_year) / "03_Rental"
    if property_id:
        row = conn.execute("SELECT label FROM properties WHERE id = ?", (property_id,)).fetchone()
        if row:
            folder = folder / row["label"]
    folder = folder / "Expenses" / "receipts"
    folder.mkdir(parents=True, exist_ok=True)

    destination = folder / original_filename
    counter = 2
    while destination.exists():
        destination = folder / f"{Path(original_filename).stem}_{counter}{Path(original_filename).suffix}"
        counter += 1
    shutil.move(str(staged_file), destination)

    text = _read(destination)
    if auth.is_vault_encryption_enabled(conn):
        vkey = auth.get_vault_key()
        if vkey:
            vault.encrypt_file(destination, vkey)
    cur = conn.execute(
        "INSERT INTO receipts(tax_year, property_id, file_path, file_hash, original_filename, "
        "vendor, receipt_date, amount, raw_text) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            tax_year, property_id, str(destination), digest, original_filename,
            parse_vendor(text), parse_date(text), parse_amount(text), text[:5000],
        ),
    )
    conn.commit()

    receipt = get(conn, int(cur.lastrowid))
    receipt["match_suggestions"] = suggest_matches(conn, receipt["id"])
    return receipt


def get(conn: sqlite3.Connection, receipt_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
    return dict(row) if row else None


def list_receipts(conn: sqlite3.Connection, tax_year: int, unlinked_only: bool = False) -> list[dict]:
    sql = (
        "SELECT id, original_filename, vendor, receipt_date, amount, transaction_id, property_id "
        "FROM receipts WHERE tax_year = ?"
    )
    if unlinked_only:
        sql += " AND transaction_id IS NULL"
    sql += " ORDER BY receipt_date DESC, id DESC"
    return [dict(r) for r in conn.execute(sql, (tax_year,))]


def suggest_matches(conn: sqlite3.Connection, receipt_id: int, limit: int = 5) -> list[dict]:
    """Find transactions this receipt plausibly belongs to.

    Amount must match within rounding. Date proximity ranks the candidates.
    """
    receipt = get(conn, receipt_id)
    if not receipt or receipt["amount"] is None:
        return []

    rows = conn.execute(
        "SELECT id, transaction_date, vendor, description, amount, category "
        "FROM transactions WHERE tax_year = ? AND ABS(amount - ?) <= ?",
        (receipt["tax_year"], receipt["amount"], AMOUNT_TOLERANCE),
    ).fetchall()

    candidates = []
    for row in rows:
        entry = dict(row)
        entry["day_gap"] = None
        if receipt["receipt_date"] and row["transaction_date"]:
            try:
                gap = abs(
                    (date.fromisoformat(row["transaction_date"])
                     - date.fromisoformat(receipt["receipt_date"])).days
                )
                if gap > DATE_WINDOW_DAYS:
                    continue
                entry["day_gap"] = gap
            except ValueError:
                pass
        candidates.append(entry)

    candidates.sort(key=lambda c: (c["day_gap"] is None, c["day_gap"] or 0))
    return candidates[:limit]


def link(conn: sqlite3.Connection, receipt_id: int, transaction_id: int | None) -> dict:
    receipt = get(conn, receipt_id)
    if not receipt:
        raise ValueError(f"Receipt {receipt_id} not found")

    conn.execute("UPDATE receipts SET transaction_id = ? WHERE id = ?", (transaction_id, receipt_id))
    if transaction_id:
        conn.execute(
            "UPDATE transactions SET receipt_path = ? WHERE id = ?",
            (receipt["file_path"], transaction_id),
        )
    conn.commit()
    return get(conn, receipt_id)


def delete(conn: sqlite3.Connection, receipt_id: int) -> None:
    receipt = get(conn, receipt_id)
    if not receipt:
        return
    if receipt["transaction_id"]:
        conn.execute(
            "UPDATE transactions SET receipt_path = NULL WHERE id = ?", (receipt["transaction_id"],)
        )
    path = Path(receipt["file_path"])
    if path.exists():
        trash = path.parent / "_trash"
        trash.mkdir(exist_ok=True)
        shutil.move(str(path), trash / path.name)
    conn.execute("DELETE FROM receipts WHERE id = ?", (receipt_id,))
    conn.commit()
