"""Cost basis engine.

This is the part that decides tax outcomes, so it is entirely deterministic —
no model is involved anywhere in this module. Lots are built from acquisitions
and consumed by dispositions in the order the chosen method dictates.

What creates a lot:
    buy, income (basis = FMV at receipt), the receive side of a trade,
    transfer_in that could not be matched to a transfer_out you own

What consumes lots:
    sell, spend, the give side of a trade

What does nothing:
    matched transfers between your own accounts, fiat deposits and withdrawals
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import date, datetime

log = logging.getLogger(__name__)

QUANTITY_EPSILON = 1e-9

ACQUISITIONS = {"buy", "income", "transfer_in"}
DISPOSITIONS = {"sell", "spend", "trade"}
NON_EVENTS = {"fiat_deposit", "fiat_withdrawal", "transfer_out", "unknown"}


class BasisError(RuntimeError):
    pass


def _as_date(iso: str) -> date:
    return datetime.fromisoformat(iso).date()


def holding_term(acquired_at: str, disposed_at: str) -> str:
    """More than one year is long term; exactly one year is still short.

    Uses the calendar anniversary rather than a 365-day count, so a leap year
    does not silently turn a same-date sale into a long-term gain.
    """
    acquired = _as_date(acquired_at)
    disposed = _as_date(disposed_at)
    try:
        anniversary = acquired.replace(year=acquired.year + 1)
    except ValueError:  # Feb 29 acquisition in a non-leap year
        anniversary = acquired.replace(year=acquired.year + 1, day=28)
    return "long" if disposed > anniversary else "short"


def rebuild(conn: sqlite3.Connection, tax_year: int, method: str = "fifo") -> dict:
    """Recompute every lot and disposal for the year from scratch.

    Rebuilding rather than incrementally patching means the result never
    depends on the order transactions happened to be imported in.
    """
    if method not in ("fifo", "specid"):
        raise BasisError(f"Unknown cost basis method: {method}")

    conn.execute(
        "DELETE FROM crypto_disposal_lots WHERE disposal_id IN "
        "(SELECT id FROM crypto_disposals WHERE tax_year = ?)",
        (tax_year,),
    )
    conn.execute("DELETE FROM crypto_disposals WHERE tax_year = ?", (tax_year,))
    conn.execute("DELETE FROM crypto_lots WHERE tax_year = ?", (tax_year,))
    conn.commit()

    # Prior-year lots carry forward. Their remaining quantity is the opening pool.
    open_lots: dict[str, list[dict]] = {}
    for row in conn.execute(
        "SELECT id, asset, acquired_at, remaining_quantity, quantity, cost_basis_usd "
        "FROM crypto_lots WHERE tax_year < ? AND remaining_quantity > ? "
        "ORDER BY acquired_at, id",
        (tax_year, QUANTITY_EPSILON),
    ):
        open_lots.setdefault(row["asset"], []).append({
            "id": row["id"],
            "acquired_at": row["acquired_at"],
            "remaining": row["remaining_quantity"],
            "unit_basis": row["cost_basis_usd"] / row["quantity"] if row["quantity"] else 0.0,
            "persisted": True,
        })

    transactions = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM crypto_transactions WHERE tax_year = ? "
            "ORDER BY occurred_at, id",
            (tax_year,),
        )
    ]

    warnings: list[str] = []
    disposals_made = 0
    lots_made = 0

    for txn in transactions:
        kind = txn["kind"]

        # A matched transfer between your own accounts is not a taxable event.
        if kind in ("transfer_in", "transfer_out") and txn["transfer_match_id"]:
            continue
        if kind in ("fiat_deposit", "fiat_withdrawal", "unknown"):
            continue
        if kind == "transfer_out" and not txn["transfer_match_id"]:
            warnings.append(
                f"Unmatched transfer out of {txn['quantity']:g} {txn['asset']} on "
                f"{txn['occurred_at'][:10]}. Confirm whether this left your control."
            )
            continue

        if kind in ("buy", "income") or (kind == "transfer_in" and not txn["transfer_match_id"]):
            basis = txn["usd_value"]
            if basis is None:
                warnings.append(
                    f"No USD value for the {kind} of {txn['quantity']:g} {txn['asset']} on "
                    f"{txn['occurred_at'][:10]}. Enter it before filing."
                )
                conn.execute(
                    "UPDATE crypto_transactions SET needs_price = 1 WHERE id = ?", (txn["id"],)
                )
                basis = 0.0
            # Acquisition fees add to basis.
            basis += txn["fee_usd"] or 0.0
            lot_id = _create_lot(
                conn, tax_year, txn["asset"], txn["occurred_at"], txn["quantity"],
                basis, txn["id"], origin=kind,
            )
            open_lots.setdefault(txn["asset"], []).append({
                "id": lot_id,
                "acquired_at": txn["occurred_at"],
                "remaining": txn["quantity"],
                "unit_basis": basis / txn["quantity"] if txn["quantity"] else 0.0,
                "persisted": True,
            })
            lots_made += 1
            continue

        if kind in ("sell", "spend", "trade"):
            proceeds = txn["usd_value"]
            if proceeds is None:
                warnings.append(
                    f"No USD value for the {kind} of {txn['quantity']:g} {txn['asset']} on "
                    f"{txn['occurred_at'][:10]}. Gain cannot be computed without it."
                )
                conn.execute(
                    "UPDATE crypto_transactions SET needs_price = 1 WHERE id = ?", (txn["id"],)
                )
                continue

            # Disposal fees reduce proceeds.
            proceeds = max(0.0, proceeds - (txn["fee_usd"] or 0.0))
            consumed, shortfall = _consume(
                open_lots.get(txn["asset"], []), txn["quantity"], method
            )
            if shortfall > QUANTITY_EPSILON:
                warnings.append(
                    f"Disposed {txn['quantity']:g} {txn['asset']} on {txn['occurred_at'][:10]} "
                    f"but only {txn['quantity'] - shortfall:g} is accounted for. "
                    f"{shortfall:g} is treated as zero basis — a purchase or transfer is missing."
                )

            disposals_made += _record_disposals(
                conn, tax_year, txn, consumed, proceeds, shortfall, method
            )

            # A trade is a sale of one asset and a purchase of another at the
            # same USD value.
            if kind == "trade" and txn["counter_asset"] and txn["counter_quantity"]:
                lot_id = _create_lot(
                    conn, tax_year, txn["counter_asset"], txn["occurred_at"],
                    txn["counter_quantity"], proceeds, txn["id"], origin="trade",
                )
                open_lots.setdefault(txn["counter_asset"], []).append({
                    "id": lot_id,
                    "acquired_at": txn["occurred_at"],
                    "remaining": txn["counter_quantity"],
                    "unit_basis": proceeds / txn["counter_quantity"],
                    "persisted": True,
                })
                lots_made += 1
            elif kind == "trade":
                warnings.append(
                    f"Trade of {txn['quantity']:g} {txn['asset']} on {txn['occurred_at'][:10]} "
                    "has no recorded asset received. The new lot could not be created."
                )

    _persist_remaining(conn, open_lots)
    conn.commit()

    return {
        "method": method,
        "lots_created": lots_made,
        "disposals_created": disposals_made,
        "warnings": warnings,
    }


def _create_lot(conn, tax_year, asset, acquired_at, quantity, basis, txn_id, origin) -> int:
    cur = conn.execute(
        "INSERT INTO crypto_lots(tax_year, asset, acquired_at, quantity, remaining_quantity, "
        "cost_basis_usd, source_transaction_id, origin) VALUES (?,?,?,?,?,?,?,?)",
        (tax_year, asset, acquired_at, quantity, quantity, basis, txn_id, origin),
    )
    return int(cur.lastrowid)


def _consume(lots: list[dict], quantity: float, method: str) -> tuple[list[dict], float]:
    """Take `quantity` out of the open lots. Returns (consumed, shortfall)."""
    if method == "fifo":
        ordered = sorted(lots, key=lambda l: (l["acquired_at"], l["id"]))
    else:  # specid — highest basis first, the usual manual choice
        ordered = sorted(lots, key=lambda l: -l["unit_basis"])

    remaining = quantity
    consumed: list[dict] = []
    for lot in ordered:
        if remaining <= QUANTITY_EPSILON:
            break
        if lot["remaining"] <= QUANTITY_EPSILON:
            continue
        take = min(lot["remaining"], remaining)
        lot["remaining"] -= take
        remaining -= take
        consumed.append({
            "lot_id": lot["id"],
            "acquired_at": lot["acquired_at"],
            "quantity": take,
            "cost_basis_usd": take * lot["unit_basis"],
        })
    return consumed, max(0.0, remaining)


def _record_disposals(conn, tax_year, txn, consumed, proceeds, shortfall, method) -> int:
    """One disposal row per holding term, since Form 8949 splits on that."""
    total_quantity = txn["quantity"]
    if total_quantity <= 0:
        return 0

    if shortfall > QUANTITY_EPSILON:
        consumed = consumed + [{
            "lot_id": None,
            "acquired_at": txn["occurred_at"],  # unknown; treated as short term
            "quantity": shortfall,
            "cost_basis_usd": 0.0,
        }]

    by_term: dict[str, list[dict]] = {}
    for entry in consumed:
        term = holding_term(entry["acquired_at"], txn["occurred_at"])
        by_term.setdefault(term, []).append(entry)

    created = 0
    for term, entries in by_term.items():
        quantity = sum(e["quantity"] for e in entries)
        basis = sum(e["cost_basis_usd"] for e in entries)
        share = quantity / total_quantity
        term_proceeds = round(proceeds * share, 2)
        basis = round(basis, 2)

        cur = conn.execute(
            "INSERT INTO crypto_disposals(tax_year, transaction_id, asset, quantity, "
            "disposed_at, proceeds_usd, cost_basis_usd, gain_loss_usd, term, method) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                tax_year, txn["id"], txn["asset"], quantity, txn["occurred_at"],
                term_proceeds, basis, round(term_proceeds - basis, 2), term, method,
            ),
        )
        disposal_id = int(cur.lastrowid)
        for entry in entries:
            if entry["lot_id"] is None:
                continue
            conn.execute(
                "INSERT INTO crypto_disposal_lots(disposal_id, lot_id, quantity, "
                "cost_basis_usd, acquired_at) VALUES (?,?,?,?,?)",
                (disposal_id, entry["lot_id"], entry["quantity"],
                 round(entry["cost_basis_usd"], 2), entry["acquired_at"]),
            )
        created += 1
    return created


def _persist_remaining(conn, open_lots: dict[str, list[dict]]) -> None:
    for lots in open_lots.values():
        for lot in lots:
            conn.execute(
                "UPDATE crypto_lots SET remaining_quantity = ? WHERE id = ?",
                (max(0.0, lot["remaining"]), lot["id"]),
            )


# ---- reads -------------------------------------------------------------

def summary(conn: sqlite3.Connection, tax_year: int) -> dict:
    rows = conn.execute(
        "SELECT term, COUNT(*) n, SUM(proceeds_usd) proceeds, SUM(cost_basis_usd) basis, "
        "SUM(gain_loss_usd) gain FROM crypto_disposals WHERE tax_year = ? GROUP BY term",
        (tax_year,),
    ).fetchall()

    terms = {
        term: {"count": 0, "proceeds": 0.0, "cost_basis": 0.0, "gain_loss": 0.0}
        for term in ("short", "long")
    }
    for row in rows:
        terms[row["term"]] = {
            "count": row["n"],
            "proceeds": round(row["proceeds"] or 0, 2),
            "cost_basis": round(row["basis"] or 0, 2),
            "gain_loss": round(row["gain"] or 0, 2),
        }

    income = conn.execute(
        "SELECT income_kind, COUNT(*) n, SUM(usd_value) total FROM crypto_transactions "
        "WHERE tax_year = ? AND kind = 'income' GROUP BY income_kind",
        (tax_year,),
    ).fetchall()

    unresolved = conn.execute(
        "SELECT COUNT(*) c FROM crypto_transactions WHERE tax_year = ? AND needs_price = 1",
        (tax_year,),
    ).fetchone()["c"]

    unreviewed = conn.execute(
        "SELECT COUNT(*) c FROM crypto_transactions WHERE tax_year = ? AND user_verified = 0",
        (tax_year,),
    ).fetchone()["c"]

    return {
        "tax_year": tax_year,
        "short_term": terms["short"],
        "long_term": terms["long"],
        "total_gain_loss": round(terms["short"]["gain_loss"] + terms["long"]["gain_loss"], 2),
        "income": [
            {"kind": r["income_kind"] or "other", "count": r["n"], "total": round(r["total"] or 0, 2)}
            for r in income
        ],
        "income_total": round(sum((r["total"] or 0) for r in income), 2),
        "needs_price": unresolved,
        "unreviewed": unreviewed,
        "ready": unresolved == 0 and unreviewed == 0,
    }


def holdings(conn: sqlite3.Connection, tax_year: int) -> list[dict]:
    """Open positions and their remaining basis at year end."""
    rows = conn.execute(
        "SELECT asset, SUM(remaining_quantity) qty, "
        "SUM(remaining_quantity * cost_basis_usd / NULLIF(quantity, 0)) basis "
        "FROM crypto_lots WHERE tax_year <= ? AND remaining_quantity > ? "
        "GROUP BY asset ORDER BY asset",
        (tax_year, QUANTITY_EPSILON),
    ).fetchall()
    return [
        {"asset": r["asset"], "quantity": r["qty"], "cost_basis": round(r["basis"] or 0, 2)}
        for r in rows
    ]


def disposal_detail(conn: sqlite3.Connection, disposal_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM crypto_disposals WHERE id = ?", (disposal_id,)).fetchone()
    if not row:
        return None
    detail = dict(row)
    detail["lots"] = [
        dict(r)
        for r in conn.execute(
            "SELECT dl.*, l.origin FROM crypto_disposal_lots dl "
            "LEFT JOIN crypto_lots l ON l.id = dl.lot_id WHERE dl.disposal_id = ?",
            (disposal_id,),
        )
    ]
    return detail
