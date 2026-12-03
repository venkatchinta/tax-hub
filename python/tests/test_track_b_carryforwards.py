"""Track B tests: Schema v6, multi-year carryforwards, rental depreciation, and foreign reporting."""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import carryforwards as cf
import checklist as checklist_builder
import expenses
from db import connection, repository as repo
from models import documents as doc_models
from models.profile import RentalProperty, TaxProfile
from output import collect


@pytest.fixture
def db(tmp_path):
    conn = connection.connect(tmp_path / "track_b.db")
    connection.migrate(conn)
    profile_2025 = TaxProfile(
        rentals=[
            RentalProperty(label="Maple St", mortgage_servicer="Example Bank"),
            RentalProperty(
                label="Harbor Flat",
                has_mortgage=False,
                is_foreign=True,
                country="Canada",
            ),
        ],
        has_foreign_accounts=True,
        foreign_account_countries=["Canada", "United Kingdom"],
    )
    repo.upsert_tax_year(conn, 2025, profile_2025)
    expenses.ensure_properties(conn, 2025, [r.label for r in profile_2025.rentals])
    repo.upsert_tax_year(conn, 2026, TaxProfile())
    yield conn
    conn.close()


# ---- Schema v6 migrations ----------------------------------------------

def test_schema_v6_migration_idempotent(db):
    version = connection.current_version(db)
    assert version >= 6
    assert connection.migrate(db) == version


def test_migration_from_v5_preserves_existing_data(tmp_path):
    from db.connection import MIGRATIONS_DIR

    conn = connection.connect(tmp_path / "upgrade_v5.db")
    for name in (
        "001_initial.sql",
        "002_rental_expenses.sql",
        "003_crypto.sql",
        "004_issues.sql",
        "005_output.sql",
    ):
        conn.executescript((MIGRATIONS_DIR / name).read_text(encoding="utf-8"))
    conn.execute(
        "INSERT INTO tax_years (year, profile_json) VALUES (2025, '{}')"
    )
    conn.execute(
        "INSERT INTO output_packages (tax_year, directory, file_manifest) "
        "VALUES (2025, '/tmp/pkg', '[]')"
    )
    conn.commit()
    assert connection.current_version(conn) == 5

    assert connection.migrate(conn) >= 6
    pkg = conn.execute("SELECT directory FROM output_packages WHERE tax_year = 2025").fetchone()
    assert pkg["directory"] == "/tmp/pkg"

    tables = {
        r["name"]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert "carryforwards" in tables
    assert "depreciation_assets" in tables
    conn.close()


# ---- Carryforwards -----------------------------------------------------

def test_carryforward_upsert_math_summary_and_delete(db):
    pal = cf.upsert_carryforward(
        db,
        tax_year=2025,
        kind="passive_loss",
        activity_name="Maple St",
        prior_unallowed=14500.00,
        current_year_change=3200.00,
        allowed_this_year=1200.00,
    )
    assert pal["ending_balance"] == 16500.00
    assert pal["source_form"] == "Form 8582"

    # Updating the same (year, kind, activity) overwrites cleanly rather than duplicating.
    updated = cf.upsert_carryforward(
        db,
        tax_year=2025,
        kind="passive_loss",
        activity_name="Maple St",
        prior_unallowed=14500.00,
        current_year_change=3200.00,
        allowed_this_year=20000.00,  # exceeds available -> clamped to 0
    )
    assert updated["ending_balance"] == 0.0

    qbi = cf.upsert_carryforward(
        db,
        tax_year=2025,
        kind="qbi_loss",
        activity_name="Rental QBI",
        prior_unallowed=4100.00,
        current_year_change=900.00,
    )
    cap = cf.upsert_carryforward(
        db,
        tax_year=2025,
        kind="capital_loss_long",
        prior_unallowed=8500.00,
        allowed_this_year=3000.00,
    )
    assert qbi["ending_balance"] == 5000.00
    assert cap["ending_balance"] == 5500.00

    summary = cf.carryforward_summary(db, 2025)
    assert summary["totals_by_kind"]["qbi_loss"] == 5000.00
    assert summary["totals_by_kind"]["capital_loss_long"] == 5500.00
    assert summary["total_ending_balance"] == 10500.00

    cf.delete_carryforward(db, cap["id"])
    assert cf.carryforward_summary(db, 2025)["total_ending_balance"] == 5000.00

    with pytest.raises(ValueError):
        cf.upsert_carryforward(db, 2025, "not_a_real_kind")
    with pytest.raises(ValueError):
        cf.upsert_carryforward(db, 2025, "qbi_loss", prior_unallowed=-50.0)


def test_carryforward_rollover_is_idempotent_and_skips_zero(db):
    cf.upsert_carryforward(db, 2025, "passive_loss", "Maple St", prior_unallowed=12000.00)
    cf.upsert_carryforward(db, 2025, "qbi_loss", "Zeroed", prior_unallowed=1000.00, allowed_this_year=1000.00)
    cf.upsert_carryforward(db, 2025, "capital_loss_short", "", prior_unallowed=4200.00, allowed_this_year=3000.00)

    first = cf.rollover_carryforwards(db, 2026)
    assert first == {"from_year": 2025, "to_year": 2026, "created": 2, "skipped": 0}

    # Edit one rolled-over row manually, then re-run rollover: manual edit must survive.
    cf.upsert_carryforward(
        db, 2026, "passive_loss", "Maple St", prior_unallowed=12000.00, current_year_change=500.00
    )
    second = cf.rollover_carryforwards(db, 2026)
    assert second == {"from_year": 2025, "to_year": 2026, "created": 0, "skipped": 2}

    items_2026 = {i["kind"]: i for i in cf.list_carryforwards(db, 2026)}
    assert items_2026["passive_loss"]["ending_balance"] == 12500.00
    assert items_2026["capital_loss_short"]["prior_unallowed"] == 1200.00
    assert "qbi_loss" not in items_2026


# ---- Rental depreciation schedules -------------------------------------

def test_macrs_straight_line_depreciation_math():
    # U.S. 27.5-yr residential rental placed in service in July (5.5 months in first year).
    first_yr = cf.compute_annual_depreciation(
        tax_year=2025,
        placed_in_service="2025-07-10",
        cost_basis=275000.00,
        recovery_years=27.5,
        asset_kind="residential_rental",
    )
    assert first_yr == round((275000.00 / 27.5) * (5.5 / 12.0), 2)

    # Full subsequent year = basis / 27.5
    full_yr = cf.compute_annual_depreciation(
        tax_year=2026,
        placed_in_service="2025-07-10",
        cost_basis=275000.00,
        recovery_years=27.5,
        prior_depreciation=first_yr,
        asset_kind="residential_rental",
    )
    assert full_yr == 10000.00

    # Foreign residential rental uses 30-yr ADS straight-line (mid-month in first year).
    foreign_full = cf.compute_annual_depreciation(
        tax_year=2025,
        placed_in_service="2022-03-01",
        cost_basis=300000.00,
        recovery_years=30.0,
        prior_depreciation=27916.67,
        asset_kind="foreign_residential_rental",
    )
    assert foreign_full == 10000.00

    # 5-yr appliance uses half-year convention in first year.
    appliance_yr1 = cf.compute_annual_depreciation(
        tax_year=2025,
        placed_in_service="2025-11-01",
        cost_basis=2000.00,
        recovery_years=5.0,
        asset_kind="appliance_5yr",
    )
    assert appliance_yr1 == 200.00

    # Never exceeds remaining undepreciated basis.
    capped = cf.compute_annual_depreciation(
        tax_year=2030,
        placed_in_service="2025-01-15",
        cost_basis=2000.00,
        recovery_years=5.0,
        prior_depreciation=1850.00,
        asset_kind="appliance_5yr",
    )
    assert capped == 150.00

    # Before placed-in-service year returns 0.0.
    assert cf.compute_annual_depreciation(2024, "2025-07-10", 275000.00, 27.5) == 0.0


def test_depreciation_crud_and_rollover(db):
    building = cf.add_depreciation_asset(
        db,
        tax_year=2025,
        property_label="Maple St",
        description="Residential building",
        placed_in_service="2020-01-15",
        cost_basis=275000.00,
        asset_kind="residential_rental",
        prior_depreciation=49583.33,
    )
    assert building["property_id"] is not None
    assert building["current_year_depreciation"] == 10000.00
    assert building["accumulated_depreciation"] == 59583.33
    assert building["remaining_basis"] == 215416.67

    # Fully depreciated appliance should NOT roll over into 2026.
    cf.add_depreciation_asset(
        db,
        tax_year=2025,
        property_label="Maple St",
        description="Old refrigerator",
        placed_in_service="2019-06-01",
        cost_basis=1000.00,
        asset_kind="appliance_5yr",
        prior_depreciation=800.00,
    )

    summary_2025 = cf.depreciation_summary(db, 2025)
    assert summary_2025["total_current_year"] == 10200.00

    rolled = cf.rollover_depreciation_assets(db, 2026)
    assert rolled == {"from_year": 2025, "to_year": 2026, "created": 1, "skipped": 0}

    assets_2026 = cf.list_depreciation_assets(db, 2026)
    assert len(assets_2026) == 1
    assert assets_2026[0]["prior_depreciation"] == 59583.33
    assert assets_2026[0]["current_year_depreciation"] == 10000.00

    # Re-running rollover is idempotent.
    assert cf.rollover_depreciation_assets(db, 2026) == {
        "from_year": 2025, "to_year": 2026, "created": 0, "skipped": 1,
    }


# ---- Foreign reporting, checklist & output packet ----------------------

def test_foreign_rental_and_accounts_in_checklist_and_packet(db):
    assert "foreign_account_statement" in doc_models.DOC_TYPES
    stmt = doc_models.ForeignAccountStatement(
        institution_name="Example Overseas Bank",
        country="Canada",
        account_type="bank",
        currency="CAD",
        max_value_usd=18500.00,
        year_end_value_usd=14200.00,
        interest_earned_usd=420.00,
    )
    assert stmt.max_value_usd == 18500.00

    profile = repo.get_profile(db, 2025)
    items = checklist_builder.build(profile)
    foreign_items = [i for i in items if i["doc_type"] == "foreign_account_statement"]
    assert len(foreign_items) == 2
    assert any("Canada" in i["label"] for i in foreign_items)
    assert any("United Kingdom" in i["label"] for i in foreign_items)
    assert any("Harbor Flat (Canada)" in i["label"] for i in items)

    # Add a carryforward, a depreciation schedule, and a verified foreign account statement.
    cf.upsert_carryforward(db, 2025, "passive_loss", "Maple St", prior_unallowed=9500.00)
    cf.add_depreciation_asset(
        db,
        tax_year=2025,
        property_label="Harbor Flat",
        description="Foreign apartment",
        placed_in_service="2023-02-01",
        cost_basis=300000.00,
        asset_kind="foreign_residential_rental",
        prior_depreciation=18750.00,
    )
    repo.insert_document(
        db,
        tax_year=2025,
        file_path="/tmp/foreign_stmt.pdf",
        file_hash="hash_foreign_2025",
        original_filename="foreign_stmt.pdf",
        doc_type="foreign_account_statement",
        source="Example Overseas Bank",
        status="verified",
        extracted_json=json.dumps(stmt.model_dump()),
        verified_at="2026-01-15T00:00:00",
    )

    packet = collect.collect(db, 2025)
    sections = packet["sections"]
    assert sections["carryforwards"]
    assert any(
        "9,500.00" in val
        for block in sections["carryforwards"]
        for _, val in block["entries"]
    )

    foreign_labels = [b["label"] for b in sections["foreign_reporting"]]
    assert any("Schedule B Part III" in lbl for lbl in foreign_labels)
    assert any("Example Overseas Bank" in lbl for lbl in foreign_labels)

    rental_labels = [b["label"] for b in sections["rental"]]
    assert any("Depreciation (Line 18)" in lbl and "Harbor Flat" in lbl for lbl in rental_labels)
