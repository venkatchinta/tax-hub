"""Bank and credit-card CSV ingest.

Every bank exports a different shape, so columns are detected by header name
rather than position. Detection is deterministic — no model involvement — and
the user can override the mapping before committing an import.
"""
from __future__ import annotations

import csv
import hashlib
import io
import logging
import re
from datetime import datetime

log = logging.getLogger(__name__)

DATE_HEADERS = ["transaction date", "trans date", "posting date", "post date", "date", "posted"]
DESC_HEADERS = ["description", "memo", "details", "transaction", "name", "payee", "merchant"]
AMOUNT_HEADERS = ["amount", "transaction amount", "amt"]
DEBIT_HEADERS = ["debit", "withdrawal", "withdrawals", "charges", "payment"]
CREDIT_HEADERS = ["credit", "deposit", "deposits"]
CATEGORY_HEADERS = ["category", "type"]

DATE_FORMATS = [
    "%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d/%m/%Y",
    "%Y/%m/%d", "%b %d, %Y", "%d-%b-%Y", "%m-%d-%Y",
]


class CSVImportError(ValueError):
    pass


def _norm(header: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", header.strip().lower())


def _find(headers: list[str], candidates: list[str]) -> str | None:
    normalized = {_norm(h): h for h in headers}
    for candidate in candidates:
        if candidate in normalized:
            return normalized[candidate]
    for candidate in candidates:  # substring pass for names like "Posting Date (ET)"
        for norm, original in normalized.items():
            if candidate in norm:
                return original
    return None


def detect_mapping(headers: list[str]) -> dict:
    """Work out which columns hold the date, description, and amount."""
    mapping = {
        "date": _find(headers, DATE_HEADERS),
        "description": _find(headers, DESC_HEADERS),
        "amount": _find(headers, AMOUNT_HEADERS),
        "debit": _find(headers, DEBIT_HEADERS),
        "credit": _find(headers, CREDIT_HEADERS),
        "source_category": _find(headers, CATEGORY_HEADERS),
    }
    if not mapping["date"]:
        raise CSVImportError(
            f"No date column found. Headers seen: {', '.join(headers)}"
        )
    if not mapping["description"]:
        raise CSVImportError(
            f"No description column found. Headers seen: {', '.join(headers)}"
        )
    if not mapping["amount"] and not (mapping["debit"] or mapping["credit"]):
        raise CSVImportError(
            f"No amount column found. Headers seen: {', '.join(headers)}"
        )
    return mapping


def parse_date(raw: str) -> str | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse_amount(raw: str) -> float | None:
    """Handle $1,234.56, (45.00) for negatives, and stray whitespace."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")")
    text = re.sub(r"[$,()\s]", "", text)
    if not text or text in {"-", "."}:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return -value if negative else value


def clean_vendor(description: str) -> str:
    """Strip the noise banks add so similar rows group together.

    'SQ *BOBS HARDWARE 04/12 #4471' becomes 'BOBS HARDWARE'.
    """
    text = description or ""
    text = re.sub(r"^(SQ|TST|PP|SP|IN)\s*\*", "", text, flags=re.I)
    text = re.sub(r"\b\d{2}/\d{2}(/\d{2,4})?\b", " ", text)
    text = re.sub(r"#\s*\w+", " ", text)
    text = re.sub(r"\b[A-Z]{2}\s*\d{5}\b", " ", text)  # trailing state + zip
    text = re.sub(r"\b\d{4,}\b", " ", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip(" -*").strip()


def dedupe_key(date: str, amount: float, description: str) -> str:
    basis = f"{date}|{amount:.2f}|{clean_vendor(description).lower()}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:32]


def read_rows(content: str, mapping: dict | None = None, expenses_are_positive: bool = False) -> tuple[list[dict], dict, list[str]]:
    """Parse CSV text into normalized transaction dicts.

    Returns (rows, mapping, problems). Expense amounts come out positive.
    Rows that look like income or transfers are marked, not dropped.
    """
    sample = content[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel

    reader = csv.DictReader(io.StringIO(content), dialect=dialect)
    headers = [h for h in (reader.fieldnames or []) if h]
    if not headers:
        raise CSVImportError("This file has no header row.")

    mapping = mapping or detect_mapping(headers)
    rows: list[dict] = []
    problems: list[str] = []

    for line_no, raw in enumerate(reader, start=2):
        date = parse_date(raw.get(mapping["date"], ""))
        description = (raw.get(mapping["description"]) or "").strip()

        if mapping.get("amount"):
            amount = parse_amount(raw.get(mapping["amount"]))
        else:
            debit = parse_amount(raw.get(mapping.get("debit"), "")) or 0.0
            credit = parse_amount(raw.get(mapping.get("credit"), "")) or 0.0
            amount = debit - credit if debit else -credit

        if not date:
            problems.append(f"Row {line_no}: unrecognized date '{raw.get(mapping['date'])}'")
            continue
        if amount is None:
            problems.append(f"Row {line_no}: unrecognized amount")
            continue
        if not description:
            problems.append(f"Row {line_no}: no description")
            continue

        # Most card exports write charges as negative. Normalize so an expense
        # is always a positive number in our database.
        normalized = amount if expenses_are_positive else -amount
        looks_like_income = normalized < 0

        rows.append({
            "transaction_date": date,
            "description": description,
            "vendor": clean_vendor(description),
            "amount": abs(normalized),
            "is_income": looks_like_income,
            "source_category": (raw.get(mapping.get("source_category")) or "").strip() or None,
            "dedupe_key": dedupe_key(date, abs(normalized), description),
        })

    return rows, mapping, problems


def guess_sign_convention(content: str, mapping: dict | None = None) -> bool:
    """True when expenses appear as positive numbers in this file.

    Banks disagree on this. Majority sign across the file is the best signal.
    """
    try:
        rows, mapping, _ = read_rows(content, mapping, expenses_are_positive=True)
    except CSVImportError:
        return False
    if not rows:
        return False
    positive_share = sum(1 for r in rows if not r["is_income"]) / len(rows)
    return positive_share >= 0.5
