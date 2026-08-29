"""Form 8949 and Schedule 1 output.

Two CSVs for capital gains (short and long term) plus one for ordinary income
from staking, mining, airdrops, and interest. Column names follow TurboTax's
crypto import shape so the files can be uploaded rather than typed.
"""
from __future__ import annotations

import csv
import io
import sqlite3
from datetime import datetime
from pathlib import Path

from crypto.basis import summary

# TurboTax's crypto CSV import expects these headers.
COLUMNS = [
    "Description",       # e.g. "0.5 BTC"
    "Date Acquired",
    "Date Sold",
    "Proceeds",
    "Cost Basis",
    "Gain/Loss",
]

INCOME_COLUMNS = ["Date", "Type", "Asset", "Quantity", "USD Value", "Account"]


def _fmt_date(iso: str) -> str:
    return datetime.fromisoformat(iso).strftime("%m/%d/%Y")


def _quantity(value: float) -> str:
    text = f"{value:.8f}".rstrip("0").rstrip(".")
    return text or "0"


def rows_for_term(conn: sqlite3.Connection, tax_year: int, term: str) -> list[dict]:
    """One row per lot consumed — the granularity Form 8949 actually wants.

    A single sale that draws on three lots is three lines, each with its own
    acquisition date, because the holding period differs per lot.
    """
    rows = conn.execute(
        "SELECT d.asset, d.disposed_at, d.proceeds_usd, d.quantity AS disposal_quantity, "
        "dl.quantity, dl.cost_basis_usd, dl.acquired_at "
        "FROM crypto_disposals d "
        "JOIN crypto_disposal_lots dl ON dl.disposal_id = d.id "
        "WHERE d.tax_year = ? AND d.term = ? "
        "ORDER BY d.disposed_at, d.id, dl.acquired_at",
        (tax_year, term),
    ).fetchall()

    out = []
    for row in rows:
        share = row["quantity"] / row["disposal_quantity"] if row["disposal_quantity"] else 0
        proceeds = round(row["proceeds_usd"] * share, 2)
        basis = round(row["cost_basis_usd"], 2)
        out.append({
            "Description": f"{_quantity(row['quantity'])} {row['asset']}",
            "Date Acquired": _fmt_date(row["acquired_at"]),
            "Date Sold": _fmt_date(row["disposed_at"]),
            "Proceeds": f"{proceeds:.2f}",
            "Cost Basis": f"{basis:.2f}",
            "Gain/Loss": f"{proceeds - basis:.2f}",
        })

    # Disposals with no lot behind them (basis gap) still have to be reported.
    orphans = conn.execute(
        "SELECT d.id, d.asset, d.quantity, d.disposed_at, d.proceeds_usd, d.cost_basis_usd "
        "FROM crypto_disposals d "
        "LEFT JOIN crypto_disposal_lots dl ON dl.disposal_id = d.id "
        "WHERE d.tax_year = ? AND d.term = ? AND dl.id IS NULL",
        (tax_year, term),
    ).fetchall()
    for row in orphans:
        out.append({
            "Description": f"{_quantity(row['quantity'])} {row['asset']}",
            "Date Acquired": "VARIOUS",
            "Date Sold": _fmt_date(row["disposed_at"]),
            "Proceeds": f"{row['proceeds_usd']:.2f}",
            "Cost Basis": f"{row['cost_basis_usd']:.2f}",
            "Gain/Loss": f"{row['proceeds_usd'] - row['cost_basis_usd']:.2f}",
        })

    return out


def income_rows(conn: sqlite3.Connection, tax_year: int) -> list[dict]:
    rows = conn.execute(
        "SELECT t.occurred_at, t.income_kind, t.asset, t.quantity, t.usd_value, "
        "a.label AS account_label FROM crypto_transactions t "
        "LEFT JOIN crypto_accounts a ON a.id = t.account_id "
        "WHERE t.tax_year = ? AND t.kind = 'income' ORDER BY t.occurred_at",
        (tax_year,),
    ).fetchall()
    return [
        {
            "Date": _fmt_date(r["occurred_at"]),
            "Type": r["income_kind"] or "other",
            "Asset": r["asset"],
            "Quantity": _quantity(r["quantity"]),
            "USD Value": f"{r['usd_value'] or 0:.2f}",
            "Account": r["account_label"] or "",
        }
        for r in rows
    ]


def _to_csv(rows: list[dict], columns: list[str]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def generate(conn: sqlite3.Connection, data_root: Path, tax_year: int) -> dict:
    """Write the three CSVs into the year's generated folder."""
    out_dir = data_root / "years" / str(tax_year) / "99_Generated"
    out_dir.mkdir(parents=True, exist_ok=True)

    files = []
    for term, name in (("short", "short_term"), ("long", "long_term")):
        rows = rows_for_term(conn, tax_year, term)
        path = out_dir / f"form_8949_{name}_{tax_year}.csv"
        path.write_text(_to_csv(rows, COLUMNS), encoding="utf-8")
        files.append({"path": str(path), "rows": len(rows), "term": term})

    income = income_rows(conn, tax_year)
    income_path = out_dir / f"schedule_1_crypto_income_{tax_year}.csv"
    income_path.write_text(_to_csv(income, INCOME_COLUMNS), encoding="utf-8")
    files.append({"path": str(income_path), "rows": len(income), "term": "income"})

    totals = summary(conn, tax_year)

    return {
        "files": files,
        "output_dir": str(out_dir),
        "summary": totals,
        "warnings": _export_warnings(totals),
    }


def _export_warnings(totals: dict) -> list[str]:
    warnings = []
    if totals["needs_price"]:
        warnings.append(
            f"{totals['needs_price']} transaction(s) still have no USD value. "
            "Their gain is understated until you enter it."
        )
    if totals["unreviewed"]:
        warnings.append(
            f"{totals['unreviewed']} transaction(s) have not been reviewed. "
            "Confirm them before filing."
        )
    return warnings


def preview(conn: sqlite3.Connection, tax_year: int) -> dict:
    """What the export would contain, without writing anything."""
    return {
        "short_term": rows_for_term(conn, tax_year, "short")[:20],
        "long_term": rows_for_term(conn, tax_year, "long")[:20],
        "income": income_rows(conn, tax_year)[:20],
        "summary": summary(conn, tax_year),
    }
