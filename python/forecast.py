"""Monthly YTD snapshot management, broker CSV P&L import, and deterministic forecast engine."""
from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
from datetime import date, datetime

import carryforwards as cf
import expenses
from crypto import parsers as crypto_parsers
from crypto.basis import summary as crypto_basis_summary
from db import repository as repo
from models.profile import TaxProfile
from tax_rules import ForecastInputs, get_country

VALID_SOURCE_TYPES = ("paystub", "brokerage_statement", "broker_csv", "manual", "mcp")
VALID_QUARTERS = ("Q1", "Q2", "Q3", "Q4", "OTHER")
VALID_JURISDICTIONS = ("federal", "state", "advance_tax", "self_assessment")
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

NUMERIC_SNAPSHOT_FIELDS = (
    "wages_ytd",
    "federal_withheld_ytd",
    "state_withheld_ytd",
    "pre_tax_retirement_ytd",
    "hsa_ytd",
    "st_gain_loss_ytd",
    "lt_gain_loss_ytd",
    "ordinary_dividends_ytd",
    "qualified_dividends_ytd",
    "interest_ytd",
    "other_income_ytd",
    "foreign_tax_paid_ytd",
)


def _ensure_profile(conn: sqlite3.Connection, tax_year: int) -> TaxProfile:
    profile = repo.get_profile(conn, tax_year)
    if not profile:
        raise ValueError(f"Set up a profile for {tax_year} first.")
    return profile


def _validate_month(month: str) -> str:
    cleaned = (month or "").strip()
    if not MONTH_RE.match(cleaned):
        raise ValueError(f"Invalid month '{month}'. Expected YYYY-MM format (e.g. 2026-06).")
    return cleaned


def _float_val(val) -> float:
    if val in (None, ""):
        return 0.0
    return round(float(val), 2)


# ---- YTD Snapshots CRUD ------------------------------------------------

def list_ytd_snapshots(
    conn: sqlite3.Connection,
    tax_year: int,
    country_code: str | None = None,
) -> list[dict]:
    sql = "SELECT * FROM monthly_ytd_snapshots WHERE tax_year = ?"
    params: list = [tax_year]
    if country_code:
        sql += " AND country_code = ?"
        params.append(country_code.strip().upper())
    sql += " ORDER BY month DESC, source_type, source_label, id DESC"
    return [dict(r) for r in conn.execute(sql, params)]


def upsert_ytd_snapshot(
    conn: sqlite3.Connection,
    tax_year: int,
    data: dict,
) -> dict:
    profile = _ensure_profile(conn, tax_year)
    month = _validate_month(data.get("month", ""))
    source_type = (data.get("source_type") or "manual").strip().lower()
    if source_type not in VALID_SOURCE_TYPES:
        raise ValueError(f"Invalid source_type '{source_type}'.")

    country = (data.get("country_code") or profile.country_code or "US").strip().upper()
    get_country(country)  # validates country code against registry

    source_label = (data.get("source_label") or "").strip() or source_type.replace("_", " ").title()
    unrealized_raw = data.get("unrealized_gain_loss")
    unrealized = round(float(unrealized_raw), 2) if unrealized_raw not in (None, "") else None

    values = {f: _float_val(data.get(f)) for f in NUMERIC_SNAPSHOT_FIELDS}

    conn.execute(
        "INSERT INTO monthly_ytd_snapshots ("
        " tax_year, country_code, month, source_type, source_label,"
        " wages_ytd, federal_withheld_ytd, state_withheld_ytd, pre_tax_retirement_ytd, hsa_ytd,"
        " st_gain_loss_ytd, lt_gain_loss_ytd, ordinary_dividends_ytd, qualified_dividends_ytd,"
        " interest_ytd, other_income_ytd, foreign_tax_paid_ytd, unrealized_gain_loss, notes, updated_at"
        ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now')) "
        "ON CONFLICT(tax_year, country_code, month, source_type, source_label) DO UPDATE SET "
        " wages_ytd = excluded.wages_ytd,"
        " federal_withheld_ytd = excluded.federal_withheld_ytd,"
        " state_withheld_ytd = excluded.state_withheld_ytd,"
        " pre_tax_retirement_ytd = excluded.pre_tax_retirement_ytd,"
        " hsa_ytd = excluded.hsa_ytd,"
        " st_gain_loss_ytd = excluded.st_gain_loss_ytd,"
        " lt_gain_loss_ytd = excluded.lt_gain_loss_ytd,"
        " ordinary_dividends_ytd = excluded.ordinary_dividends_ytd,"
        " qualified_dividends_ytd = excluded.qualified_dividends_ytd,"
        " interest_ytd = excluded.interest_ytd,"
        " other_income_ytd = excluded.other_income_ytd,"
        " foreign_tax_paid_ytd = excluded.foreign_tax_paid_ytd,"
        " unrealized_gain_loss = excluded.unrealized_gain_loss,"
        " notes = excluded.notes,"
        " updated_at = datetime('now')",
        (
            tax_year,
            country,
            month,
            source_type,
            source_label,
            values["wages_ytd"],
            values["federal_withheld_ytd"],
            values["state_withheld_ytd"],
            values["pre_tax_retirement_ytd"],
            values["hsa_ytd"],
            values["st_gain_loss_ytd"],
            values["lt_gain_loss_ytd"],
            values["ordinary_dividends_ytd"],
            values["qualified_dividends_ytd"],
            values["interest_ytd"],
            values["other_income_ytd"],
            values["foreign_tax_paid_ytd"],
            unrealized,
            data.get("notes"),
        ),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM monthly_ytd_snapshots "
        "WHERE tax_year = ? AND country_code = ? AND month = ? AND source_type = ? AND source_label = ?",
        (tax_year, country, month, source_type, source_label),
    ).fetchone()
    return dict(row)


def delete_ytd_snapshot(conn: sqlite3.Connection, snapshot_id: int) -> None:
    conn.execute("DELETE FROM monthly_ytd_snapshots WHERE id = ?", (snapshot_id,))
    conn.commit()


# ---- Estimated / Advance Tax Payments ----------------------------------

def list_estimated_payments(
    conn: sqlite3.Connection,
    tax_year: int,
    country_code: str | None = None,
) -> list[dict]:
    sql = "SELECT * FROM estimated_payments WHERE tax_year = ?"
    params: list = [tax_year]
    if country_code:
        sql += " AND country_code = ?"
        params.append(country_code.strip().upper())
    sql += " ORDER BY payment_date DESC, id DESC"
    return [dict(r) for r in conn.execute(sql, params)]


def add_estimated_payment(
    conn: sqlite3.Connection,
    tax_year: int,
    data: dict,
) -> dict:
    profile = _ensure_profile(conn, tax_year)
    country = (data.get("country_code") or profile.country_code or "US").strip().upper()
    get_country(country)

    quarter = (data.get("quarter") or "Q1").strip().upper()
    if quarter not in VALID_QUARTERS:
        raise ValueError(f"Invalid quarter '{quarter}'.")

    jurisdiction = (data.get("jurisdiction") or ("advance_tax" if country == "IN" else "federal")).strip().lower()
    if jurisdiction not in VALID_JURISDICTIONS:
        raise ValueError(f"Invalid jurisdiction '{jurisdiction}'.")

    payment_date = (data.get("payment_date") or "").strip()
    if not ISO_DATE_RE.match(payment_date):
        raise ValueError("payment_date must be in YYYY-MM-DD format.")

    amount = round(float(data.get("amount") or 0.0), 2)
    if amount <= 0:
        raise ValueError("Estimated payment amount must be positive.")

    cur = conn.execute(
        "INSERT INTO estimated_payments(tax_year, country_code, quarter, jurisdiction, payment_date, amount, notes) "
        "VALUES (?,?,?,?,?,?,?)",
        (tax_year, country, quarter, jurisdiction, payment_date, amount, data.get("notes")),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM estimated_payments WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def delete_estimated_payment(conn: sqlite3.Connection, payment_id: int) -> None:
    conn.execute("DELETE FROM estimated_payments WHERE id = ?", (payment_id,))
    conn.commit()


# ---- Broker CSV -> Monthly YTD P&L Importer ----------------------------

def _robinhood_dividend_events(content: str) -> set[tuple[str, str, float]]:
    """Identify Robinhood CDIV/DIV rows so they map to dividends rather than interest."""
    text = content.lstrip("\ufeff")
    lines = text.splitlines()
    start = 0
    for i, line in enumerate(lines[:12]):
        if line.count(",") >= 3:
            start = i
            break
    reader = csv.DictReader(io.StringIO("\n".join(lines[start:])))
    div_keys: set[tuple[str, str, float]] = set()
    for row in reader:
        code = (crypto_parsers._first(row, ("trans code", "transaction code")) or "").strip().upper()
        if code not in ("CDIV", "DIV"):
            continue
        occurred = crypto_parsers._ts(
            crypto_parsers._first(row, ("activity date", "process date", "settle date")) or ""
        )
        instrument = (crypto_parsers._first(row, ("instrument",)) or "USD").upper().strip()
        amount = crypto_parsers._num(crypto_parsers._first(row, ("amount",)))
        if occurred and amount is not None:
            div_keys.add((occurred, instrument, round(abs(amount), 2)))
    return div_keys


def import_broker_csv_to_ytd(
    conn: sqlite3.Connection,
    tax_year: int,
    content: str,
    source_label: str = "Robinhood",
    month: str | None = None,
    country_code: str | None = None,
) -> dict:
    """Compute FIFO realized ST/LT gains, dividends & interest from a broker CSV into monthly_ytd_snapshots."""
    profile = _ensure_profile(conn, tax_year)
    country = (country_code or profile.country_code or "US").strip().upper()
    rule = get_country(country)
    fiscal_months = set(rule.fiscal_months(tax_year))
    ordered_months = rule.fiscal_months(tax_year)

    events, fmt = crypto_parsers.parse(content)
    div_keys = _robinhood_dividend_events(content) if fmt == "robinhood" else set()

    # Determine target month
    event_months_in_year = sorted(
        {ev["occurred_at"][:7] for ev in events if ev.get("occurred_at") and ev["occurred_at"][:7] in fiscal_months}
    )
    if month:
        target_month = _validate_month(month)
    elif event_months_in_year:
        target_month = event_months_in_year[-1]
    else:
        target_month = ordered_months[min(date.today().month - 1, 11)] if tax_year == date.today().year else ordered_months[-1]

    # Sort all events chronologically up through target_month (including prior-year buys for cost basis!)
    sortable = [ev for ev in events if ev.get("occurred_at")]
    sortable.sort(key=lambda e: e["occurred_at"])

    lots: dict[str, list[dict]] = {}
    st_gain = 0.0
    lt_gain = 0.0
    dividends = 0.0
    interest = 0.0
    other_income = 0.0
    realized_sales = 0
    unmatched_sales = 0
    warnings: list[str] = []

    for ev in sortable:
        ev_month = ev["occurred_at"][:7]
        if ev_month > target_month:
            continue
        asset = (ev.get("asset") or "").upper()
        qty = float(ev.get("quantity") or 0.0)
        usd = ev.get("usd_value")
        fee = float(ev.get("fee_usd") or 0.0)
        dt = datetime.fromisoformat(ev["occurred_at"])
        kind = ev.get("kind")

        if kind == "buy" and asset and qty > 0:
            total_cost = float(usd) + fee if usd is not None else fee
            lots.setdefault(asset, []).append({
                "acquired": dt,
                "qty": qty,
                "unit_cost": total_cost / qty if qty > 0 else 0.0,
            })
        elif kind == "sell" and asset and qty > 0:
            proceeds = max(0.0, (float(usd) if usd is not None else 0.0) - fee)
            unit_proceeds = proceeds / qty if qty > 0 else 0.0
            in_target_fy = ev_month in fiscal_months
            if in_target_fy:
                realized_sales += 1

            rem = qty
            asset_lots = lots.get(asset, [])
            while rem > 1e-9 and asset_lots:
                lot = asset_lots[0]
                take = min(rem, lot["qty"])
                lot["qty"] -= take
                rem -= take
                if lot["qty"] <= 1e-9:
                    asset_lots.pop(0)
                if in_target_fy:
                    gain = (unit_proceeds - lot["unit_cost"]) * take
                    if (dt - lot["acquired"]).days > 365:
                        lt_gain += gain
                    else:
                        st_gain += gain

            if rem > 1e-6 and in_target_fy:
                unmatched_sales += 1
                warnings.append(
                    f"Unmatched sale of {rem:g} {asset} in {ev_month} (no prior buy lot in CSV; "
                    "excluded from gain calculation rather than assuming $0 basis)."
                )
        elif kind == "income" and ev_month in fiscal_months:
            val = float(usd if usd is not None else qty)
            key = (ev["occurred_at"], asset, round(abs(val), 2))
            if key in div_keys:
                dividends += val
            elif ev.get("income_kind") == "interest":
                interest += val
            else:
                other_income += val

    label = (source_label or fmt.title()).strip()
    snapshot = upsert_ytd_snapshot(
        conn,
        tax_year,
        {
            "country_code": country,
            "month": target_month,
            "source_type": "broker_csv",
            "source_label": label,
            "st_gain_loss_ytd": round(st_gain, 2),
            "lt_gain_loss_ytd": round(lt_gain, 2),
            "ordinary_dividends_ytd": round(dividends, 2),
            "interest_ytd": round(interest, 2),
            "other_income_ytd": round(other_income, 2),
            "notes": f"Imported from {fmt} CSV ({len(events)} rows parsed)",
        },
    )
    return {
        "snapshot": snapshot,
        "import_summary": {
            "format": fmt,
            "month": target_month,
            "events_parsed": len(events),
            "realized_sales": realized_sales,
            "unmatched_sales": unmatched_sales,
            "warnings": warnings,
        },
    }


def sync_verified_docs_to_ytd(conn: sqlite3.Connection, tax_year: int) -> dict:
    """Import verified paystub, monthly_brokerage_statement, and in_capital_gains docs as YTD snapshots."""
    profile = _ensure_profile(conn, tax_year)
    country = (profile.country_code or "US").strip().upper()
    rows = conn.execute(
        "SELECT id, doc_type, source, original_filename, extracted_json "
        "FROM documents WHERE tax_year = ? AND status = 'verified' "
        "AND doc_type IN ('paystub', 'monthly_brokerage_statement', 'in_capital_gains') "
        "ORDER BY id",
        (tax_year,),
    ).fetchall()

    synced: list[dict] = []
    for row in rows:
        try:
            fields = json.loads(row["extracted_json"] or "{}")
        except ValueError:
            fields = {}
        month = fields.get("statement_month") or f"{tax_year}-12"
        if not MONTH_RE.match(str(month)):
            continue
        label = (fields.get("payer_name") or row["source"] or row["original_filename"] or f"Doc #{row['id']}").strip()

        if row["doc_type"] == "paystub":
            payload = {
                "country_code": country,
                "month": month,
                "source_type": "paystub",
                "source_label": label,
                "wages_ytd": fields.get("gross_pay_ytd") or 0.0,
                "federal_withheld_ytd": fields.get("federal_tax_withheld_ytd") or 0.0,
                "state_withheld_ytd": fields.get("state_tax_withheld_ytd") or 0.0,
                "pre_tax_retirement_ytd": fields.get("pre_tax_retirement_ytd") or 0.0,
                "hsa_ytd": fields.get("hsa_contributions_ytd") or 0.0,
                "notes": f"Synced from verified paystub #{row['id']}",
            }
        elif row["doc_type"] == "monthly_brokerage_statement":
            payload = {
                "country_code": country,
                "month": month,
                "source_type": "brokerage_statement",
                "source_label": label,
                "st_gain_loss_ytd": fields.get("short_term_gain_loss_ytd") or 0.0,
                "lt_gain_loss_ytd": fields.get("long_term_gain_loss_ytd") or 0.0,
                "ordinary_dividends_ytd": fields.get("ordinary_dividends_ytd") or 0.0,
                "qualified_dividends_ytd": fields.get("qualified_dividends_ytd") or 0.0,
                "interest_ytd": fields.get("interest_income_ytd") or 0.0,
                "foreign_tax_paid_ytd": fields.get("foreign_tax_paid_ytd") or 0.0,
                "federal_withheld_ytd": fields.get("federal_tax_withheld_ytd") or 0.0,
                "unrealized_gain_loss": fields.get("unrealized_gain_loss"),
                "notes": f"Synced from verified monthly statement #{row['id']}",
            }
        else:  # in_capital_gains
            payload = {
                "country_code": "IN",
                "month": month,
                "source_type": "brokerage_statement",
                "source_label": label,
                "st_gain_loss_ytd": fields.get("short_term_gain_loss") or 0.0,
                "lt_gain_loss_ytd": fields.get("long_term_gain_loss") or 0.0,
                "ordinary_dividends_ytd": fields.get("dividend_income") or 0.0,
                "unrealized_gain_loss": fields.get("unrealized_gain_loss"),
                "notes": f"Synced from verified India capital gains #{row['id']}",
            }
        synced.append(upsert_ytd_snapshot(conn, tax_year, payload))

    return {"synced": len(synced), "snapshots": synced}


# ---- Deterministic Forecast Assembly -----------------------------------

def _aggregate_snapshots_through_month(snapshots: list[dict], target_month: str | None) -> dict:
    """Take ONLY the latest snapshot <= target_month per (source_type, source_label) and sum."""
    latest: dict[tuple[str, str], dict] = {}
    for s in sorted(snapshots, key=lambda r: (r["month"], r["id"])):
        if target_month and s["month"] > target_month:
            continue
        latest[(s["source_type"], s["source_label"])] = s

    totals = {f: 0.0 for f in NUMERIC_SNAPSHOT_FIELDS}
    totals["unrealized_gain_loss"] = 0.0
    totals["has_unrealized"] = False
    totals["has_paystub"] = False
    totals["has_broker"] = False
    totals["source_count"] = len(latest)

    for (src_type, _), s in latest.items():
        if src_type == "paystub":
            totals["has_paystub"] = True
        if src_type in ("brokerage_statement", "broker_csv", "mcp"):
            totals["has_broker"] = True
        for f in NUMERIC_SNAPSHOT_FIELDS:
            totals[f] += float(s.get(f) or 0.0)
        if s.get("unrealized_gain_loss") is not None:
            totals["unrealized_gain_loss"] += float(s["unrealized_gain_loss"])
            totals["has_unrealized"] = True

    return totals


def _verified_doc_aggregates(conn: sqlite3.Connection, tax_year: int) -> dict:
    rows = conn.execute(
        "SELECT doc_type, extracted_json FROM documents WHERE tax_year = ? AND status = 'verified'",
        (tax_year,),
    ).fetchall()
    out = {
        "wages": 0.0,
        "fed_wh": 0.0,
        "state_wh": 0.0,
        "pretax_ret": 0.0,
        "hsa": 0.0,
        "st_cg": 0.0,
        "lt_cg": 0.0,
        "ord_div": 0.0,
        "qual_div": 0.0,
        "interest": 0.0,
        "rental": 0.0,
        "other": 0.0,
        "ftc": 0.0,
        "has_wage_docs": False,
        "has_broker_docs": False,
        "has_any": bool(rows),
    }

    for r in rows:
        try:
            f = json.loads(r["extracted_json"] or "{}")
        except ValueError:
            f = {}
        dt = r["doc_type"]

        if dt == "W-2":
            out["has_wage_docs"] = True
            out["wages"] += float(f.get("wages_box1") or 0.0)
            out["fed_wh"] += float(f.get("federal_tax_withheld_box2") or 0.0)
            out["state_wh"] += float(f.get("state_tax_box17") or 0.0)
            out["pretax_ret"] += float(f.get("box12_d_401k") or 0.0)
            out["hsa"] += float(f.get("box12_w_employer_hsa") or 0.0)
        elif dt == "in_form16":
            out["has_wage_docs"] = True
            out["wages"] += float(f.get("gross_salary") or 0.0)
            out["fed_wh"] += float(f.get("tds_deducted") or 0.0)
        elif dt == "in_ais_26as":
            if not out["has_wage_docs"]:
                out["wages"] += float(f.get("salary_income") or 0.0)
            out["interest"] += float(f.get("interest_income") or 0.0)
            out["ord_div"] += float(f.get("dividend_income") or 0.0)
            out["fed_wh"] += float(f.get("tds_total") or 0.0)
        elif dt == "in_capital_gains":
            out["has_broker_docs"] = True
            out["st_cg"] += float(f.get("short_term_gain_loss") or 0.0)
            out["lt_cg"] += float(f.get("long_term_gain_loss") or 0.0)
            out["ord_div"] += float(f.get("dividend_income") or 0.0)
        elif dt in ("1099-B", "1099-DA"):
            out["has_broker_docs"] = True
            st_p = float(f.get("short_term_proceeds") or 0.0)
            st_b = float(f.get("short_term_cost_basis") or 0.0)
            lt_p = float(f.get("long_term_proceeds") or 0.0)
            lt_b = float(f.get("long_term_cost_basis") or 0.0)
            out["st_cg"] += st_p - st_b
            out["lt_cg"] += lt_p - lt_b
            out["fed_wh"] += float(f.get("federal_tax_withheld") or f.get("federal_tax_withheld_box4") or 0.0)
        elif dt == "1099-DIV":
            out["has_broker_docs"] = True
            out["ord_div"] += float(f.get("total_ordinary_dividends_box1a") or 0.0)
            out["qual_div"] += float(f.get("qualified_dividends_box1b") or 0.0)
            out["lt_cg"] += float(f.get("total_capital_gain_dist_box2a") or 0.0)
            out["ftc"] += float(f.get("foreign_tax_paid_box7") or 0.0)
            out["fed_wh"] += float(f.get("federal_tax_withheld_box4") or 0.0)
        elif dt == "1099-INT":
            out["has_broker_docs"] = True
            out["interest"] += float(f.get("interest_income_box1") or 0.0)
            out["fed_wh"] += float(f.get("federal_tax_withheld_box4") or 0.0)
        elif dt == "1099-NEC":
            out["other"] += float(f.get("nonemployee_compensation_box1") or 0.0)
            out["fed_wh"] += float(f.get("federal_tax_withheld_box4") or 0.0)
        elif dt == "1099-MISC":
            out["rental"] += float(f.get("rents_box1") or 0.0)
            out["other"] += float(f.get("other_income_box3") or 0.0)
            out["fed_wh"] += float(f.get("federal_tax_withheld_box4") or 0.0)
        elif dt == "1099-R":
            taxable = f.get("taxable_amount_box2a")
            gross = f.get("gross_distribution_box1")
            out["other"] += float(taxable if taxable is not None else (gross or 0.0))
            out["fed_wh"] += float(f.get("federal_tax_withheld_box4") or 0.0)
            out["state_wh"] += float(f.get("state_tax_withheld_box14") or 0.0)
        elif dt == "K-1":
            out["other"] += float(f.get("ordinary_business_income") or 0.0)
            out["rental"] += float(f.get("rental_real_estate_income") or 0.0)
            out["interest"] += float(f.get("interest_income") or 0.0)
            out["ord_div"] += float(f.get("dividend_income") or 0.0)
    return out


def _prior_year_us_safe_harbor(conn: sqlite3.Connection, tax_year: int) -> tuple[float | None, float | None]:
    row = conn.execute(
        "SELECT extracted_json FROM documents "
        "WHERE tax_year = ? AND doc_type = 'tax_return_federal' AND status = 'verified' "
        "ORDER BY verified_at DESC, id DESC LIMIT 1",
        (tax_year - 1,),
    ).fetchone()
    if not row:
        return None, None
    try:
        f = json.loads(row["extracted_json"] or "{}")
    except ValueError:
        return None, None
    total_tax = f.get("total_tax")
    agi = f.get("adjusted_gross_income")
    return (
        float(total_tax) if total_tax is not None else None,
        float(agi) if agi is not None else None,
    )


def compute_year_forecast(
    conn: sqlite3.Connection,
    tax_year: int,
    country_code: str | None = None,
    annualize: bool = True,
) -> dict:
    """Build inputs from YTD snapshots, verified docs, carryforwards, rentals, and payments, then run tax rules."""
    profile = repo.get_profile(conn, tax_year) or TaxProfile()
    code = (country_code or profile.country_code or "US").strip().upper()
    rule = get_country(code)
    fiscal_months = rule.fiscal_months(tax_year)
    month_index = {m: i + 1 for i, m in enumerate(fiscal_months)}

    snapshots = list_ytd_snapshots(conn, tax_year, code)
    payments = list_estimated_payments(conn, tax_year, code)
    docs = _verified_doc_aggregates(conn, tax_year)

    sched_e = expenses.schedule_e_summary(conn, tax_year)
    depr = cf.depreciation_summary(conn, tax_year)
    rental_net = round(docs["rental"] - float(sched_e["total_deductible"]) - float(depr["total_current_year"]), 2)

    cf_summary = cf.carryforward_summary(conn, tax_year)
    cap_loss_cf = round(
        float(cf_summary["totals_by_kind"].get("capital_loss_short", 0.0))
        + float(cf_summary["totals_by_kind"].get("capital_loss_long", 0.0)),
        2,
    )

    crypto_summary = crypto_basis_summary(conn, tax_year)
    prior_total_tax, prior_agi = _prior_year_us_safe_harbor(conn, tax_year) if code == "US" else (None, None)

    est_fed = round(
        sum(float(p["amount"]) for p in payments if p["jurisdiction"] in ("federal", "advance_tax", "self_assessment")),
        2,
    )
    est_state = round(sum(float(p["amount"]) for p in payments if p["jurisdiction"] == "state"), 2)

    def build_inputs_for(snap_agg: dict, elapsed: int, should_annualize: bool) -> ForecastInputs:
        use_snap_wages = snap_agg["has_paystub"] or not docs["has_wage_docs"]
        use_snap_broker = snap_agg["has_broker"] or not docs["has_broker_docs"]

        wages = snap_agg["wages_ytd"] if use_snap_wages else docs["wages"]
        fed_wh = snap_agg["federal_withheld_ytd"] if use_snap_wages else docs["fed_wh"]
        state_wh = snap_agg["state_withheld_ytd"] if use_snap_wages else docs["state_wh"]
        pretax_ret = snap_agg["pre_tax_retirement_ytd"] if use_snap_wages else docs["pretax_ret"]
        hsa = snap_agg["hsa_ytd"] if use_snap_wages else docs["hsa"]

        # Include brokerage withholding/manual adjustments even when W-2s exist
        if not use_snap_wages and snap_agg["wages_ytd"] == 0 and snap_agg["federal_withheld_ytd"] > 0:
            fed_wh += snap_agg["federal_withheld_ytd"]

        st_cg = snap_agg["st_gain_loss_ytd"] if use_snap_broker else docs["st_cg"]
        lt_cg = snap_agg["lt_gain_loss_ytd"] if use_snap_broker else docs["lt_cg"]
        ord_div = snap_agg["ordinary_dividends_ytd"] if use_snap_broker else docs["ord_div"]
        qual_div = snap_agg["qualified_dividends_ytd"] if use_snap_broker else docs["qual_div"]
        interest = snap_agg["interest_ytd"] if use_snap_broker else docs["interest"]
        ftc = snap_agg["foreign_tax_paid_ytd"] if use_snap_broker else docs["ftc"]
        other = snap_agg["other_income_ytd"] + docs["other"]

        # Add crypto realized disposals & income when no broker snapshots/1099-DA cover them
        if not snap_agg["has_broker"] and not docs["has_broker_docs"]:
            st_cg += float(crypto_summary["short_term"]["gain_loss"])
            lt_cg += float(crypto_summary["long_term"]["gain_loss"])
            other += float(crypto_summary["income_total"])

        return ForecastInputs(
            tax_year=tax_year,
            filing_status=profile.filing_status,
            tax_regime=profile.tax_regime,
            months_elapsed=elapsed,
            annualize=should_annualize,
            wages=wages,
            expected_annual_bonus=profile.expected_annual_bonus,
            pre_tax_retirement=pretax_ret,
            hsa_contributions=hsa,
            st_gain_loss=st_cg,
            lt_gain_loss=lt_cg,
            ordinary_dividends=ord_div,
            qualified_dividends=qual_div,
            interest_income=interest,
            rental_net_income=rental_net,
            other_income=other,
            capital_loss_carryforward=cap_loss_cf,
            federal_withheld=fed_wh,
            state_withheld=state_wh,
            estimated_federal_paid=est_fed,
            estimated_state_paid=est_state,
            foreign_tax_paid=ftc,
            state_tax_rate_pct=profile.state_tax_rate_pct,
            prior_year_total_tax=prior_total_tax,
            prior_year_agi=prior_agi,
            india_deductions_80c=profile.india_deductions_80c,
            india_deductions_80d=profile.india_deductions_80d,
            india_hra_exemption=profile.india_hra_exemption,
        )

    snapshot_months = [m for m in fiscal_months if any(s["month"] == m for s in snapshots)]
    # Also include any out-of-window snapshot months just in case
    for s in sorted({s["month"] for s in snapshots}):
        if s not in snapshot_months:
            snapshot_months.append(s)

    timeline: list[dict] = []
    for m in snapshot_months:
        agg_m = _aggregate_snapshots_through_month(snapshots, m)
        elapsed_m = month_index.get(m, 12)
        res_m = rule.compute_forecast(build_inputs_for(agg_m, elapsed_m, annualize))
        timeline.append({
            "month": m,
            "months_elapsed": elapsed_m,
            "wages_ytd": round(agg_m["wages_ytd"], 2),
            "investment_pnl_ytd": round(
                agg_m["st_gain_loss_ytd"] + agg_m["lt_gain_loss_ytd"] + agg_m["ordinary_dividends_ytd"] + agg_m["interest_ytd"],
                2,
            ),
            "unrealized_gain_loss": round(agg_m["unrealized_gain_loss"], 2) if agg_m["has_unrealized"] else None,
            "withheld_ytd": round(agg_m["federal_withheld_ytd"] + agg_m["state_withheld_ytd"], 2),
            "estimated_paid_ytd": round(est_fed + est_state, 2),
            "projected_total_tax": res_m["projected_total_tax"],
            "projected_balance_due": res_m["projected_balance_due"],
        })

    latest_agg = _aggregate_snapshots_through_month(snapshots, None)
    if snapshot_months:
        elapsed = month_index.get(snapshot_months[-1], 12)
    elif docs["has_any"]:
        elapsed = 12
    else:
        today_ym = date.today().strftime("%Y-%m")
        elapsed = month_index.get(today_ym, 12)

    forecast_result = rule.compute_forecast(build_inputs_for(latest_agg, elapsed, annualize))

    return {
        **forecast_result,
        "monthly_timeline": timeline,
        "snapshots": snapshots,
        "estimated_payments": payments,
        "sources_used": {
            "snapshot_sources": latest_agg["source_count"],
            "verified_docs": docs["has_any"],
            "prior_year_return_found": prior_total_tax is not None,
            "capital_loss_carryforward": cap_loss_cf,
            "rental_net_income": rental_net,
            "unrealized_gain_loss": round(latest_agg["unrealized_gain_loss"], 2) if latest_agg["has_unrealized"] else None,
        },
        "country_metadata": rule.metadata(tax_year),
    }
