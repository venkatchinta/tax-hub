"""Tests for Schema v7, pluggable multi-country tax rules (US & India), monthly YTD snapshots, and forecast endpoints."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

import checklist as checklist_builder
import forecast as forecast_engine
from db import connection, repository as repo
from models.documents import DOC_TYPES, schema_for
from models.profile import Employer, BrokerageAccount, TaxProfile
from security import auth
from tax_rules import CountryTaxRule, ForecastInputs, get_country, list_countries, register_country
from tax_rules.base import _REGISTRY


@pytest.fixture(autouse=True)
def _reset_auth_state(monkeypatch):
    monkeypatch.delenv("TAXHUB_SESSION_TOKEN", raising=False)
    auth.STATE.session_token = None
    auth.STATE.unlocked = True
    auth.STATE.vault_key = None
    auth.STATE.last_activity = time.monotonic()
    yield
    auth.STATE.session_token = None
    auth.STATE.unlocked = True
    auth.STATE.vault_key = None


@pytest.fixture
def conn(tmp_path):
    db = connection.connect(tmp_path / "app.db")
    connection.migrate(db)
    yield db
    db.close()


# ---- Schema v7 & Migration Preservation --------------------------------

def test_schema_v7_migration_idempotent_and_preserves_prior_rows(tmp_path):
    db_path = tmp_path / "upgrade.db"
    db = connection.connect(db_path)

    # Apply only migrations 001..006 first to simulate a v6 database
    for number, sql_path in connection._migration_files():
        if number <= 6:
            db.executescript(sql_path.read_text(encoding="utf-8"))
    db.commit()
    assert connection.current_version(db) == 6

    repo.upsert_tax_year(db, 2025, TaxProfile(filing_status="single"))
    db.execute(
        "INSERT INTO carryforwards(tax_year, kind, activity_name, prior_unallowed, ending_balance) "
        "VALUES (2025, 'capital_loss_short', 'Broker', 4000, 4000)"
    )
    db.commit()

    # Now migrate to v7
    new_ver = connection.migrate(db)
    assert new_ver == 7
    assert connection.migrate(db) == 7  # idempotent

    # Earlier rows survived
    cf_row = db.execute("SELECT ending_balance FROM carryforwards WHERE tax_year = 2025").fetchone()
    assert cf_row["ending_balance"] == 4000.0
    db.close()


# ---- Country Registry --------------------------------------------------

def test_country_registry_defaults_and_extensibility():
    codes = [c["code"] for c in list_countries(2026)]
    assert "US" in codes
    assert "IN" in codes
    assert get_country("US").currency_code == "USD"
    assert get_country("IN").currency_code == "INR"
    assert get_country("IN").fiscal_year_start_month == 4

    with pytest.raises(ValueError):
        get_country("ZZ")

    class DummyCountryRule(CountryTaxRule):
        code = "CA"
        name = "Canada"
        currency_code = "CAD"
        currency_symbol = "C$"
        fiscal_year_start_month = 1

        def fiscal_year_label(self, tax_year: int) -> str:
            return f"{tax_year}"

        def fiscal_months(self, tax_year: int) -> list[str]:
            return [f"{tax_year}-{m:02d}" for m in range(1, 13)]

        def filing_statuses(self) -> list[dict]:
            return [{"code": "single", "label": "Single"}]

        def tax_regimes(self) -> list[dict]:
            return [{"code": "standard", "label": "Standard"}]

        def quarterly_deadlines(self, tax_year: int) -> list[dict]:
            return []

        def supported_doc_types(self) -> list[str]:
            return []

        def compute_forecast(self, inputs: ForecastInputs) -> dict:
            return {"country_code": "CA", "projected_total_tax": 0.0}

    try:
        register_country(DummyCountryRule())
        assert get_country("CA").currency_symbol == "C$"
    finally:
        _REGISTRY.pop("CA", None)


# ---- US Tax Rules Deterministic Math -----------------------------------

def test_us_tax_rules_brackets_ltcg_surtaxes_safe_harbor_and_annualization():
    us = get_country("US")

    # 1. Single filer 2025: $100,000 wages, std ded $15,000 -> $85,000 taxable
    res = us.compute_forecast(ForecastInputs(
        tax_year=2025,
        filing_status="single",
        months_elapsed=12,
        annualize=False,
        wages=100_000.0,
        federal_withheld=15_000.0,
        state_tax_rate_pct=5.0,
    ))
    assert res["income_summary"]["agi"] == 100_000.0
    assert res["income_summary"]["taxable_income"] == 85_000.0
    # 11925*0.10 + (48475-11925)*0.12 + (85000-48475)*0.22 = 1192.5 + 4386.0 + 8035.5 = 13614.0
    assert res["tax_breakdown"]["ordinary_income_tax"] == pytest.approx(13_614.0, abs=0.05)
    assert res["tax_breakdown"]["projected_state_tax"] == pytest.approx(5_000.0, abs=0.05)
    assert res["projected_total_tax"] == pytest.approx(18_614.0, abs=0.05)

    # 2. High-earner MFJ 2026: LTCG stacking + Form 8959 + Form 8960 + Prior-year Safe Harbor (110% rule)
    high = us.compute_forecast(ForecastInputs(
        tax_year=2026,
        filing_status="married_filing_jointly",
        months_elapsed=12,
        annualize=False,
        wages=300_000.0,
        lt_gain_loss=50_000.0,
        qualified_dividends=10_000.0,
        ordinary_dividends=10_000.0,
        capital_loss_carryforward=5_000.0,
        federal_withheld=45_000.0,
        prior_year_total_tax=40_000.0,
        prior_year_agi=220_000.0,  # > $150k -> 110% prior-year safe harbor = $44,000
    ))
    assert high["tax_breakdown"]["additional_medicare_tax"] == pytest.approx(450.0, abs=0.05)  # 0.9% * ($300k - $250k)
    assert high["tax_breakdown"]["niit"] == pytest.approx(2_090.0, abs=0.05)  # 3.8% * min($55k net inv, $105k over $250k)
    assert high["safe_harbor"]["prior_year_pct_applied"] == 110
    assert high["safe_harbor"]["prior_year_safe_harbor"] == 44_000.0
    assert high["safe_harbor"]["met"] is True  # $45k withheld >= $44k safe harbor

    # 3. Capital loss $3,000 cap & next-year carryforward
    loss = us.compute_forecast(ForecastInputs(
        tax_year=2025,
        filing_status="single",
        months_elapsed=12,
        annualize=False,
        wages=80_000.0,
        st_gain_loss=-10_000.0,
    ))
    assert loss["income_summary"]["allowed_capital_gain_loss"] == -3_000.0
    assert loss["income_summary"]["capital_loss_carryforward_next"] == 7_000.0
    assert loss["income_summary"]["agi"] == 77_000.0

    # 4. Mid-year annualization: wages scale 2x at month 6, realized ST gain does NOT scale
    mid = us.compute_forecast(ForecastInputs(
        tax_year=2026,
        filing_status="single",
        months_elapsed=6,
        annualize=True,
        wages=60_000.0,
        st_gain_loss=15_000.0,
        expected_annual_bonus=10_000.0,
    ))
    assert mid["income_summary"]["wages_and_bonus"] == 130_000.0  # 60k * 2 + 10k bonus
    assert mid["income_summary"]["st_gain_loss"] == 15_000.0  # NOT doubled


# ---- India Tax Rules Deterministic Math --------------------------------

def test_india_new_vs_old_regime_capital_gains_and_advance_tax():
    india = get_country("IN")

    # 1. Salary ₹12,50,000 in FY 2025-26 New Regime: std ded ₹75,000 -> ₹11,75,000 taxable -> 87A zero tax!
    zero_tax = india.compute_forecast(ForecastInputs(
        tax_year=2025,
        filing_status="individual_below_60",
        tax_regime="new",
        months_elapsed=12,
        annualize=False,
        wages=1_250_000.0,
    ))
    assert zero_tax["projected_total_tax"] == 0.0
    assert zero_tax["safe_harbor"]["advance_tax_required"] is False

    # 2. Equity STCG ₹1,00,000 (20% = 20,000) + LTCG ₹2,25,000 (12.5% over ₹1,25,000 = 12,500) + Salary ₹20,00,000
    # Plus compare Old Regime with full deductions vs New Regime
    comp = india.compute_forecast(ForecastInputs(
        tax_year=2025,
        filing_status="individual_below_60",
        tax_regime="new",
        months_elapsed=12,
        annualize=False,
        wages=2_000_000.0,
        st_gain_loss=100_000.0,
        lt_gain_loss=225_000.0,
        india_deductions_80c=150_000.0,
        india_deductions_80d=50_000.0,
        india_hra_exemption=300_000.0,
    ))
    assert comp["tax_breakdown"]["stcg_tax_111a"] == pytest.approx(20_000.0, abs=0.05)
    assert comp["tax_breakdown"]["ltcg_tax_112a"] == pytest.approx(12_500.0, abs=0.05)
    assert comp["regime_comparison"]["new"]["total_tax"] != comp["regime_comparison"]["old"]["total_tax"]
    assert comp["safe_harbor"]["advance_tax_required"] is True
    assert [q["cumulative_pct"] for q in comp["quarterly_schedule"]] == [15.0, 45.0, 75.0, 100.0]


# ---- India Checklist & New Doc Schemas ---------------------------------

def test_india_checklist_and_new_doc_schemas():
    for dt in ("paystub", "monthly_brokerage_statement", "in_form16", "in_ais_26as", "in_capital_gains", "in_itr"):
        assert dt in DOC_TYPES
        assert schema_for(dt) is not None

    in_profile = TaxProfile(
        country_code="IN",
        filing_status="individual_below_60",
        tax_regime="new",
        employers=[Employer(name="Acme India Pvt Ltd")],
        brokerages=[BrokerageAccount(institution="Demo Broker IN")],
        expect_federal_return=True,
    )
    items = checklist_builder.build(in_profile)
    doc_types = {item["doc_type"] for item in items}
    assert {"in_form16", "in_capital_gains", "in_ais_26as", "in_itr"} <= doc_types

    # Default US profile checklist still emits W-2 and 1099-B
    us_items = checklist_builder.build(TaxProfile(employers=[Employer(name="Acme US")]))
    assert any(i["doc_type"] == "W-2" for i in us_items)


# ---- Robinhood CSV -> Monthly YTD Snapshot Importer --------------------

def test_robinhood_csv_ytd_realized_pnl_dividends_and_unmatched_warning(conn):
    repo.upsert_tax_year(conn, 2025, TaxProfile(country_code="US", filing_status="single"))

    csv_text = "\n".join([
        "Activity Date,Process Date,Settle Date,Instrument,Description,Trans Code,Quantity,Price,Amount",
        '01/15/2024,01/15/2024,01/17/2024,AAPL,Apple Buy,BUY,10,$150.00,"($1,500.00)"',
        '02/01/2025,02/01/2025,02/03/2025,MSFT,Microsoft Buy,BUY,5,$400.00,"($2,000.00)"',
        '05/10/2025,05/10/2025,05/12/2025,AAPL,Apple LT Sell,SELL,10,$200.00,"$2,000.00"',
        '06/15/2025,06/15/2025,06/17/2025,MSFT,Microsoft ST Sell,SELL,5,$440.00,"$2,200.00"',
        '06/20/2025,06/20/2025,06/20/2025,AAPL,Cash Dividend,CDIV,0,,$45.50',
        '06/25/2025,06/25/2025,06/25/2025,,Interest Payment,INT,0,,$18.25',
        '06/28/2025,06/28/2025,06/28/2025,NVDA,Unmatched Sale,SELL,2,$120.00,$240.00',
    ])

    result = forecast_engine.import_broker_csv_to_ytd(conn, 2025, csv_text, source_label="Robinhood")
    snap = result["snapshot"]
    summary = result["import_summary"]

    assert summary["format"] == "robinhood"
    assert summary["month"] == "2025-06"
    assert snap["lt_gain_loss_ytd"] == pytest.approx(500.0, abs=0.01)   # (200-150)*10
    assert snap["st_gain_loss_ytd"] == pytest.approx(200.0, abs=0.01)   # (440-400)*5
    assert snap["ordinary_dividends_ytd"] == pytest.approx(45.50, abs=0.01)
    assert snap["interest_ytd"] == pytest.approx(18.25, abs=0.01)
    assert summary["unmatched_sales"] == 1
    assert len(summary["warnings"]) == 1


# ---- FastAPI End-to-End Forecast & Timeline Tests ----------------------

def test_forecast_api_endpoints_and_multi_month_non_double_counting(tmp_path):
    import server

    server.startup(tmp_path)
    client = TestClient(server.app)

    # Setup prior year 2025 verified return for safe harbor + 2026 profile
    r25 = client.put("/years/2025/profile", json={"profile": {"filing_status": "single", "is_prior_year_archive": True}})
    assert r25.status_code == 200
    server.repo.insert_document(
        server.conn,
        tax_year=2025,
        file_path=str(tmp_path / "ret2025.pdf"),
        file_hash="hash2025",
        original_filename="ret2025.pdf",
        doc_type="tax_return_federal",
        source="IRS",
        status="verified",
        extracted_json=json.dumps({"adjusted_gross_income": 120_000.0, "total_tax": 18_000.0}),
    )

    r26 = client.put("/years/2026/profile", json={
        "profile": {
            "country_code": "US",
            "filing_status": "single",
            "state_tax_rate_pct": 4.0,
        }
    })
    assert r26.status_code == 200

    # List countries
    ctry = client.get("/tax-rules/countries?year=2026")
    assert ctry.status_code == 200
    assert {c["code"] for c in ctry.json()["countries"]} >= {"US", "IN"}

    # Add paystub snapshot in Mar & Jun for same source — must NOT double-count Mar + Jun!
    assert client.post("/years/2026/ytd-snapshots", json={
        "month": "2026-03",
        "source_type": "paystub",
        "source_label": "Acme Corp",
        "wages_ytd": 30_000.0,
        "federal_withheld_ytd": 4_500.0,
    }).status_code == 200

    assert client.post("/years/2026/ytd-snapshots", json={
        "month": "2026-06",
        "source_type": "paystub",
        "source_label": "Acme Corp",
        "wages_ytd": 60_000.0,
        "federal_withheld_ytd": 9_000.0,
    }).status_code == 200

    # Record a Q1 estimated tax payment
    pay_res = client.post("/years/2026/estimated-payments", json={
        "quarter": "Q1",
        "jurisdiction": "federal",
        "payment_date": "2026-04-15",
        "amount": 1_500.0,
    })
    assert pay_res.status_code == 200
    pay_id = pay_res.json()["id"]

    # Fetch forecast
    fc = client.get("/years/2026/forecast?annualize=true")
    assert fc.status_code == 200
    body = fc.json()
    assert body["country_code"] == "US"
    assert body["months_elapsed"] == 6
    assert body["income_summary"]["wages_and_bonus"] == 120_000.0  # latest snapshot (60k) annualized 2x, NOT 90k*2!
    assert body["payments_summary"]["estimated_federal_paid"] == 1_500.0
    assert body["safe_harbor"]["prior_year_safe_harbor"] == 18_000.0
    assert len(body["monthly_timeline"]) == 2
    assert [t["month"] for t in body["monthly_timeline"]] == ["2026-03", "2026-06"]

    # Sync a verified paystub document
    server.repo.insert_document(
        server.conn,
        tax_year=2026,
        file_path=str(tmp_path / "stub_aug.pdf"),
        file_hash="hash_stub_aug",
        original_filename="stub_aug.pdf",
        doc_type="paystub",
        source="Acme Corp",
        status="verified",
        extracted_json=json.dumps({
            "statement_month": "2026-08",
            "gross_pay_ytd": 80_000.0,
            "federal_tax_withheld_ytd": 12_000.0,
        }),
    )
    sync_res = client.post("/years/2026/ytd-snapshots/sync-docs")
    assert sync_res.status_code == 200
    assert sync_res.json()["synced"] == 1

    # Switch preview to India on /forecast
    in_fc = client.get("/years/2026/forecast?country=IN&annualize=true")
    assert in_fc.status_code == 200
    assert in_fc.json()["country_code"] == "IN"
    assert "regime_comparison" in in_fc.json()

    # Delete estimated payment and snapshot cleanly
    assert client.delete(f"/estimated-payments/{pay_id}").status_code == 200
    snaps = client.get("/years/2026/ytd-snapshots").json()["snapshots"]
    assert client.delete(f"/ytd-snapshots/{snaps[0]['id']}").status_code == 200
