"""Deterministic multi-year tax carryforwards and rental depreciation schedules.

Zero LLM calls — every balance and MACRS straight-line depreciation figure is
computed by plain deterministic math so outcomes stay reproducible across years.
"""
from __future__ import annotations

import sqlite3
from datetime import date

CARRYFORWARD_KINDS = {
    "passive_loss": ("Passive activity loss (Form 8582)", "Form 8582"),
    "qbi_loss": ("Qualified business loss (Form 8995)", "Form 8995"),
    "capital_loss_short": ("Short-term capital loss (Schedule D)", "Schedule D"),
    "capital_loss_long": ("Long-term capital loss (Schedule D)", "Schedule D"),
    "charitable": ("Charitable contribution carryover (Schedule A)", "Schedule A"),
}

DEFAULT_RECOVERY_YEARS = {
    "residential_rental": 27.5,          # IRS MACRS GDS residential rental
    "foreign_residential_rental": 30.0,  # IRS MACRS ADS foreign residential rental (post-2017)
    "improvement": 27.5,
    "appliance_5yr": 5.0,
    "land_improvement_15yr": 15.0,
}

MID_MONTH_KINDS = {"residential_rental", "foreign_residential_rental", "improvement"}


# ---- carryforwards -----------------------------------------------------

def upsert_carryforward(
    conn: sqlite3.Connection,
    tax_year: int,
    kind: str,
    activity_name: str = "",
    prior_unallowed: float = 0.0,
    current_year_change: float = 0.0,
    allowed_this_year: float = 0.0,
    source_form: str | None = None,
    notes: str | None = None,
) -> dict:
    """Insert or update a carryforward row and compute its ending balance."""
    if kind not in CARRYFORWARD_KINDS:
        raise ValueError(f"Unknown carryforward kind '{kind}'.")
    if prior_unallowed < 0 or allowed_this_year < 0:
        raise ValueError("prior_unallowed and allowed_this_year must be non-negative.")

    activity = (activity_name or "").strip()
    form = source_form or CARRYFORWARD_KINDS[kind][1]
    ending = round(max(0.0, float(prior_unallowed) + float(current_year_change) - float(allowed_this_year)), 2)

    conn.execute(
        "INSERT INTO carryforwards "
        "(tax_year, kind, activity_name, prior_unallowed, current_year_change, allowed_this_year, "
        " ending_balance, source_form, notes, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,datetime('now')) "
        "ON CONFLICT(tax_year, kind, activity_name) DO UPDATE SET "
        " prior_unallowed = excluded.prior_unallowed, "
        " current_year_change = excluded.current_year_change, "
        " allowed_this_year = excluded.allowed_this_year, "
        " ending_balance = excluded.ending_balance, "
        " source_form = excluded.source_form, "
        " notes = excluded.notes, "
        " updated_at = datetime('now')",
        (
            tax_year,
            kind,
            activity,
            round(float(prior_unallowed), 2),
            round(float(current_year_change), 2),
            round(float(allowed_this_year), 2),
            ending,
            form,
            notes,
        ),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM carryforwards WHERE tax_year = ? AND kind = ? AND activity_name = ?",
        (tax_year, kind, activity),
    ).fetchone()
    return dict(row)


def list_carryforwards(
    conn: sqlite3.Connection,
    tax_year: int,
    kind: str | None = None,
) -> list[dict]:
    sql = "SELECT * FROM carryforwards WHERE tax_year = ?"
    params: list = [tax_year]
    if kind:
        sql += " AND kind = ?"
        params.append(kind)
    sql += " ORDER BY kind, activity_name"
    return [dict(r) for r in conn.execute(sql, params)]


def delete_carryforward(conn: sqlite3.Connection, entry_id: int) -> None:
    conn.execute("DELETE FROM carryforwards WHERE id = ?", (entry_id,))
    conn.commit()


def carryforward_summary(conn: sqlite3.Connection, tax_year: int) -> dict:
    items = list_carryforwards(conn, tax_year)
    totals_by_kind = {k: 0.0 for k in CARRYFORWARD_KINDS}
    for item in items:
        totals_by_kind[item["kind"]] = round(totals_by_kind[item["kind"]] + item["ending_balance"], 2)
    return {
        "tax_year": tax_year,
        "items": items,
        "totals_by_kind": totals_by_kind,
        "total_ending_balance": round(sum(totals_by_kind.values()), 2),
    }


def rollover_carryforwards(conn: sqlite3.Connection, target_year: int) -> dict:
    """Copy positive ending balances from target_year - 1 into target_year as prior_unallowed.

    Idempotent: existing rows in target_year are never overwritten so manual edits survive.
    """
    prior_year = target_year - 1
    prior_items = list_carryforwards(conn, prior_year)
    created, skipped = 0, 0
    for item in prior_items:
        if item["ending_balance"] <= 0:
            continue
        exists = conn.execute(
            "SELECT id FROM carryforwards WHERE tax_year = ? AND kind = ? AND activity_name = ?",
            (target_year, item["kind"], item["activity_name"]),
        ).fetchone()
        if exists:
            skipped += 1
            continue
        upsert_carryforward(
            conn,
            tax_year=target_year,
            kind=item["kind"],
            activity_name=item["activity_name"],
            prior_unallowed=item["ending_balance"],
            current_year_change=0.0,
            allowed_this_year=0.0,
            source_form=item["source_form"],
            notes=f"Rolled over from {prior_year}",
        )
        created += 1
    return {"from_year": prior_year, "to_year": target_year, "created": created, "skipped": skipped}


# ---- rental depreciation schedules ------------------------------------

def _parse_iso_date(raw: str) -> date:
    try:
        return date.fromisoformat(str(raw).strip()[:10])
    except ValueError as exc:
        raise ValueError(f"placed_in_service must be YYYY-MM-DD (got '{raw}').") from exc


def compute_annual_depreciation(
    tax_year: int,
    placed_in_service: str,
    cost_basis: float,
    recovery_years: float,
    prior_depreciation: float = 0.0,
    asset_kind: str = "residential_rental",
) -> float:
    """Compute straight-line MACRS depreciation for tax_year.

    Uses the IRS mid-month convention for residential real property and structural
    improvements (Pub. 946 Table A-6 / ADS 30-year for foreign residential rental),
    and straight-line half-year first-year proration for 5-year / 15-year assets.
    Never exceeds remaining undepreciated basis.
    """
    if cost_basis <= 0 or recovery_years <= 0:
        return 0.0
    remaining = max(0.0, float(cost_basis) - float(prior_depreciation))
    if remaining <= 0:
        return 0.0

    start = _parse_iso_date(placed_in_service)
    if tax_year < start.year:
        return 0.0

    full_year = float(cost_basis) / float(recovery_years)
    if tax_year == start.year:
        if asset_kind in MID_MONTH_KINDS:
            months_factor = (12 - start.month + 0.5) / 12.0
            amount = full_year * months_factor
        else:
            amount = full_year * 0.5
    else:
        amount = full_year

    return round(min(amount, remaining), 2)


def add_depreciation_asset(
    conn: sqlite3.Connection,
    tax_year: int,
    property_label: str,
    description: str,
    placed_in_service: str,
    cost_basis: float,
    asset_kind: str = "residential_rental",
    recovery_years: float | None = None,
    prior_depreciation: float = 0.0,
    property_id: int | None = None,
    notes: str | None = None,
) -> dict:
    if asset_kind not in DEFAULT_RECOVERY_YEARS:
        raise ValueError(f"Unknown asset_kind '{asset_kind}'.")
    if cost_basis <= 0:
        raise ValueError("cost_basis must be positive.")
    if prior_depreciation < 0:
        raise ValueError("prior_depreciation must be non-negative.")

    _parse_iso_date(placed_in_service)
    years = float(recovery_years) if recovery_years else DEFAULT_RECOVERY_YEARS[asset_kind]
    current_depr = compute_annual_depreciation(
        tax_year=tax_year,
        placed_in_service=placed_in_service,
        cost_basis=cost_basis,
        recovery_years=years,
        prior_depreciation=prior_depreciation,
        asset_kind=asset_kind,
    )

    if property_id is None and property_label:
        row = conn.execute(
            "SELECT id FROM properties WHERE tax_year = ? AND LOWER(label) = LOWER(?)",
            (tax_year, property_label.strip()),
        ).fetchone()
        if row:
            property_id = row["id"]

    cur = conn.execute(
        "INSERT INTO depreciation_assets "
        "(tax_year, property_id, property_label, description, asset_kind, placed_in_service, "
        " cost_basis, recovery_years, prior_depreciation, current_year_depreciation, notes) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            tax_year,
            property_id,
            property_label.strip(),
            description.strip(),
            asset_kind,
            placed_in_service.strip()[:10],
            round(float(cost_basis), 2),
            years,
            round(float(prior_depreciation), 2),
            current_depr,
            notes,
        ),
    )
    conn.commit()
    return _enrich_asset(
        dict(conn.execute("SELECT * FROM depreciation_assets WHERE id = ?", (cur.lastrowid,)).fetchone())
    )


def _enrich_asset(row: dict) -> dict:
    accumulated = round(row["prior_depreciation"] + row["current_year_depreciation"], 2)
    remaining = round(max(0.0, row["cost_basis"] - accumulated), 2)
    return {
        **row,
        "accumulated_depreciation": accumulated,
        "remaining_basis": remaining,
    }


def list_depreciation_assets(
    conn: sqlite3.Connection,
    tax_year: int,
    property_id: int | None = None,
) -> list[dict]:
    sql = "SELECT * FROM depreciation_assets WHERE tax_year = ?"
    params: list = [tax_year]
    if property_id is not None:
        sql += " AND property_id = ?"
        params.append(property_id)
    sql += " ORDER BY property_label, placed_in_service, id"
    return [_enrich_asset(dict(r)) for r in conn.execute(sql, params)]


def delete_depreciation_asset(conn: sqlite3.Connection, asset_id: int) -> None:
    conn.execute("DELETE FROM depreciation_assets WHERE id = ?", (asset_id,))
    conn.commit()


def depreciation_summary(
    conn: sqlite3.Connection,
    tax_year: int,
    property_id: int | None = None,
) -> dict:
    assets = list_depreciation_assets(conn, tax_year, property_id)
    by_property: dict[str, float] = {}
    for asset in assets:
        lbl = asset["property_label"]
        by_property[lbl] = round(by_property.get(lbl, 0.0) + asset["current_year_depreciation"], 2)
    return {
        "tax_year": tax_year,
        "assets": assets,
        "by_property": by_property,
        "total_current_year": round(sum(a["current_year_depreciation"] for a in assets), 2),
        "total_basis": round(sum(a["cost_basis"] for a in assets), 2),
        "total_remaining_basis": round(sum(a["remaining_basis"] for a in assets), 2),
    }


def rollover_depreciation_assets(conn: sqlite3.Connection, target_year: int) -> dict:
    """Carry active depreciable assets from target_year - 1 into target_year."""
    prior_year = target_year - 1
    prior_assets = list_depreciation_assets(conn, prior_year)
    created, skipped = 0, 0
    for asset in prior_assets:
        if asset["remaining_basis"] <= 0:
            continue
        exists = conn.execute(
            "SELECT id FROM depreciation_assets "
            "WHERE tax_year = ? AND LOWER(property_label) = LOWER(?) "
            "  AND LOWER(description) = LOWER(?) AND placed_in_service = ?",
            (target_year, asset["property_label"], asset["description"], asset["placed_in_service"]),
        ).fetchone()
        if exists:
            skipped += 1
            continue
        add_depreciation_asset(
            conn,
            tax_year=target_year,
            property_label=asset["property_label"],
            description=asset["description"],
            placed_in_service=asset["placed_in_service"],
            cost_basis=asset["cost_basis"],
            asset_kind=asset["asset_kind"],
            recovery_years=asset["recovery_years"],
            prior_depreciation=asset["accumulated_depreciation"],
            notes=asset["notes"],
        )
        created += 1
    return {"from_year": prior_year, "to_year": target_year, "created": created, "skipped": skipped}
