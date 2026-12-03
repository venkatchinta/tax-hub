"""Crypto ledger orchestration: import, transfer matching, review.

Transfer matching is the piece that prevents the most expensive kind of error.
Moving coins between your own wallets is not a sale, but every exchange reports
it as a withdrawal and the receiving side reports a deposit. Left unmatched,
those look like a disposal and a fresh purchase, inventing a taxable gain that
never happened.
"""
from __future__ import annotations

import hashlib
import logging
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from crypto import parsers
from crypto.basis import rebuild

log = logging.getLogger(__name__)

TRANSFER_WINDOW_HOURS = 72
QUANTITY_TOLERANCE = 0.02   # network fees shave a little off in transit


# ---- accounts ----------------------------------------------------------

def ensure_accounts(conn: sqlite3.Connection, tax_year: int, labels: list[str]) -> list[dict]:
    for label in labels:
        if label.strip():
            conn.execute(
                "INSERT OR IGNORE INTO crypto_accounts(tax_year, label) VALUES (?, ?)",
                (tax_year, label.strip()),
            )
    conn.commit()
    return list_accounts(conn, tax_year)


def list_accounts(conn: sqlite3.Connection, tax_year: int) -> list[dict]:
    return [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM crypto_accounts WHERE tax_year = ? ORDER BY label", (tax_year,)
        )
    ]


# ---- import ------------------------------------------------------------

def preview(content: str, fmt: str | None = None) -> dict:
    events, detected = parsers.parse(content, fmt)
    by_kind: dict[str, int] = {}
    missing_price = 0
    for event in events:
        by_kind[event["kind"]] = by_kind.get(event["kind"], 0) + 1
        if event["usd_value"] is None and event["kind"] in ("buy", "sell", "trade", "income", "spend"):
            missing_price += 1
    return {
        "format": detected,
        "total_rows": len(events),
        "by_kind": by_kind,
        "missing_usd_value": missing_price,
        "sample": events[:10],
    }


def import_csv(
    conn: sqlite3.Connection,
    data_root: Path,
    tax_year: int,
    account_id: int | None,
    content: str,
    filename: str,
    fmt: str | None = None,
) -> dict:
    events, detected = parsers.parse(content, fmt)
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()

    account_label = "unassigned"
    if account_id:
        row = conn.execute("SELECT label FROM crypto_accounts WHERE id = ?", (account_id,)).fetchone()
        if row:
            account_label = row["label"]

    archive = data_root / "years" / str(tax_year) / "05_Other" / "Crypto" / account_label
    archive.mkdir(parents=True, exist_ok=True)
    (archive / filename).write_text(content, encoding="utf-8")

    cur = conn.execute(
        "INSERT INTO crypto_imports(tax_year, account_id, source_file, file_hash, format, row_count) "
        "VALUES (?,?,?,?,?,?)",
        (tax_year, account_id, filename, digest, detected, len(events)),
    )
    import_id = int(cur.lastrowid)

    imported, skipped, out_of_year = 0, 0, 0
    for event in events:
        occurred = event["occurred_at"]
        if not occurred:
            skipped += 1
            continue
        if datetime.fromisoformat(occurred).year != tax_year:
            # Prior-year buys still matter: they carry the basis for this year's
            # sales. They are stored under their own year, not discarded.
            event_year = datetime.fromisoformat(occurred).year
            if event_year > tax_year:
                out_of_year += 1
                continue
            target_year = event_year
            _ensure_year(conn, target_year)
        else:
            target_year = tax_year

        key = parsers.dedupe_key(
            account_label, occurred, event["kind"], event["asset"],
            event["quantity"], event["external_id"],
        )
        if conn.execute(
            "SELECT id FROM crypto_transactions WHERE dedupe_key = ?", (key,)
        ).fetchone():
            skipped += 1
            continue

        needs_price = int(
            event["usd_value"] is None
            and event["kind"] in ("buy", "sell", "trade", "income", "spend")
        )
        conn.execute(
            "INSERT INTO crypto_transactions(tax_year, account_id, occurred_at, kind, asset, "
            "quantity, usd_value, fee_usd, counter_asset, counter_quantity, income_kind, "
            "source_file, external_id, dedupe_key, needs_price) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                target_year, account_id, occurred, event["kind"], event["asset"],
                event["quantity"], event["usd_value"], event["fee_usd"],
                event["counter_asset"], event["counter_quantity"], event["income_kind"],
                filename, event["external_id"], key, needs_price,
            ),
        )
        imported += 1

    conn.execute(
        "UPDATE crypto_imports SET imported_count = ?, skipped_count = ? WHERE id = ?",
        (imported, skipped, import_id),
    )
    conn.commit()

    matched = match_transfers(conn, tax_year)

    return {
        "import_id": import_id,
        "format": detected,
        "imported": imported,
        "skipped": skipped,
        "after_tax_year": out_of_year,
        "transfers_matched": matched,
    }


def _ensure_year(conn: sqlite3.Connection, year: int) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO tax_years(year, profile_json) VALUES (?, '{}')", (year,)
    )


# ---- transfer matching -------------------------------------------------

def match_transfers(conn: sqlite3.Connection, tax_year: int) -> int:
    """Pair transfer_out with transfer_in across your own accounts.

    A pair must be the same asset, close in quantity (network fees shave a
    little off), and within a few days. Matched pairs are excluded from gain
    calculation entirely — basis carries across untouched.
    """
    outs = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM crypto_transactions WHERE tax_year = ? AND kind = 'transfer_out' "
            "AND transfer_match_id IS NULL ORDER BY occurred_at",
            (tax_year,),
        )
    ]
    ins = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM crypto_transactions WHERE tax_year = ? AND kind = 'transfer_in' "
            "AND transfer_match_id IS NULL ORDER BY occurred_at",
            (tax_year,),
        )
    ]

    claimed: set[int] = set()
    matched = 0

    for out in outs:
        best, best_gap = None, None
        out_time = datetime.fromisoformat(out["occurred_at"])

        for incoming in ins:
            if incoming["id"] in claimed or incoming["asset"] != out["asset"]:
                continue
            if incoming["account_id"] == out["account_id"] and incoming["account_id"] is not None:
                continue  # a transfer to itself is not a transfer

            in_time = datetime.fromisoformat(incoming["occurred_at"])
            delta = in_time - out_time
            # Date-only exports (such as Robinhood Activity CSV) record 00:00:00 UTC,
            # so a same-day deposit can appear earlier than an exact-timestamp withdrawal.
            same_day_date_only = (
                in_time.hour == 0
                and in_time.minute == 0
                and in_time.second == 0
                and in_time.date() == out_time.date()
            )
            if not (
                same_day_date_only
                or timedelta(0) <= delta <= timedelta(hours=TRANSFER_WINDOW_HOURS)
            ):
                continue

            larger = max(out["quantity"], incoming["quantity"])
            if larger and abs(out["quantity"] - incoming["quantity"]) / larger > QUANTITY_TOLERANCE:
                continue

            gap = abs(delta.total_seconds())
            if best_gap is None or gap < best_gap:
                best, best_gap = incoming, gap

        if best:
            claimed.add(best["id"])
            conn.execute(
                "UPDATE crypto_transactions SET transfer_match_id = ?, needs_review = 0 WHERE id = ?",
                (best["id"], out["id"]),
            )
            conn.execute(
                "UPDATE crypto_transactions SET transfer_match_id = ?, needs_review = 0 WHERE id = ?",
                (out["id"], best["id"]),
            )
            matched += 1

    conn.commit()
    return matched


def unmatched_transfers(conn: sqlite3.Connection, tax_year: int) -> list[dict]:
    """Transfers with no counterpart — each is either a real disposal or a gap."""
    return [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM crypto_transactions WHERE tax_year = ? "
            "AND kind IN ('transfer_in','transfer_out') AND transfer_match_id IS NULL "
            "ORDER BY occurred_at",
            (tax_year,),
        )
    ]


def link_transfer(conn: sqlite3.Connection, out_id: int, in_id: int) -> dict:
    """Manually pair two transfers the automatic matcher missed."""
    rows = {
        r["id"]: dict(r)
        for r in conn.execute(
            "SELECT * FROM crypto_transactions WHERE id IN (?, ?)", (out_id, in_id)
        )
    }
    if len(rows) != 2:
        raise ValueError("Both transactions must exist.")
    if rows[out_id]["kind"] != "transfer_out" or rows[in_id]["kind"] != "transfer_in":
        raise ValueError("Pair a transfer out with a transfer in.")
    if rows[out_id]["asset"] != rows[in_id]["asset"]:
        raise ValueError("Transfers must be the same asset.")

    conn.execute(
        "UPDATE crypto_transactions SET transfer_match_id = ?, needs_review = 0, "
        "user_verified = 1 WHERE id = ?", (in_id, out_id)
    )
    conn.execute(
        "UPDATE crypto_transactions SET transfer_match_id = ?, needs_review = 0, "
        "user_verified = 1 WHERE id = ?", (out_id, in_id)
    )
    conn.commit()
    return {"linked": [out_id, in_id]}


def unlink_transfer(conn: sqlite3.Connection, txn_id: int) -> None:
    row = conn.execute(
        "SELECT transfer_match_id FROM crypto_transactions WHERE id = ?", (txn_id,)
    ).fetchone()
    if row and row["transfer_match_id"]:
        conn.execute(
            "UPDATE crypto_transactions SET transfer_match_id = NULL, needs_review = 1 "
            "WHERE id IN (?, ?)", (txn_id, row["transfer_match_id"])
        )
        conn.commit()


# ---- review ------------------------------------------------------------

def list_transactions(
    conn: sqlite3.Connection,
    tax_year: int,
    kind: str | None = None,
    asset: str | None = None,
    needs_review: bool | None = None,
    needs_price: bool | None = None,
    limit: int = 500,
    offset: int = 0,
) -> dict:
    where = ["t.tax_year = ?"]
    params: list = [tax_year]
    if kind:
        where.append("t.kind = ?")
        params.append(kind)
    if asset:
        where.append("t.asset = ?")
        params.append(asset.upper())
    if needs_review is not None:
        where.append("t.user_verified = ?")
        params.append(0 if needs_review else 1)
    if needs_price is not None:
        where.append("t.needs_price = ?")
        params.append(1 if needs_price else 0)

    clause = " AND ".join(where)
    total = conn.execute(
        f"SELECT COUNT(*) c FROM crypto_transactions t WHERE {clause}", params
    ).fetchone()["c"]

    rows = conn.execute(
        f"SELECT t.*, a.label AS account_label FROM crypto_transactions t "
        f"LEFT JOIN crypto_accounts a ON a.id = t.account_id WHERE {clause} "
        "ORDER BY t.occurred_at DESC, t.id DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    ).fetchall()

    return {"transactions": [dict(r) for r in rows], "total": total}


def update_transaction(conn: sqlite3.Connection, txn_id: int, **fields) -> dict:
    """Manual reclassification. This is the escape hatch for DeFi and anything
    the parsers could not interpret."""
    allowed = {
        "kind", "asset", "quantity", "usd_value", "fee_usd", "counter_asset",
        "counter_quantity", "income_kind", "notes",
    }
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if "kind" in updates and updates["kind"] not in parsers.KINDS:
        raise ValueError(f"Unknown transaction type: {updates['kind']}")

    if updates:
        assignments = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(
            f"UPDATE crypto_transactions SET {assignments} WHERE id = ?",
            (*updates.values(), txn_id),
        )
    if "usd_value" in updates:
        conn.execute("UPDATE crypto_transactions SET needs_price = 0 WHERE id = ?", (txn_id,))
    conn.commit()
    return get_transaction(conn, txn_id)


def verify(conn: sqlite3.Connection, txn_id: int) -> dict:
    conn.execute(
        "UPDATE crypto_transactions SET user_verified = 1, needs_review = 0 WHERE id = ?", (txn_id,)
    )
    conn.commit()
    return get_transaction(conn, txn_id)


def verify_bulk(conn: sqlite3.Connection, ids: list[int]) -> int:
    for txn_id in ids:
        conn.execute(
            "UPDATE crypto_transactions SET user_verified = 1, needs_review = 0 WHERE id = ?",
            (txn_id,),
        )
    conn.commit()
    return len(ids)


def get_transaction(conn: sqlite3.Connection, txn_id: int) -> dict | None:
    row = conn.execute(
        "SELECT t.*, a.label AS account_label FROM crypto_transactions t "
        "LEFT JOIN crypto_accounts a ON a.id = t.account_id WHERE t.id = ?",
        (txn_id,),
    ).fetchone()
    return dict(row) if row else None


def recompute(conn: sqlite3.Connection, tax_year: int, method: str = "fifo") -> dict:
    return rebuild(conn, tax_year, method)
