"""Track C tests: smarter cross-checks and IRS tax threshold evaluators."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from db import connection, repository as repo
from issues import engine
from models.profile import TaxProfile


def _make_db(tmp_path: Path, filing_status: str = "married_filing_jointly", year: int = 2025):
    conn = connection.connect(tmp_path / f"track_c_{filing_status}_{year}.db")
    connection.migrate(conn)
    repo.upsert_tax_year(conn, year, TaxProfile(filing_status=filing_status))
    return conn


def _add_verified_doc(conn, year: int, doc_type: str, source: str, fields: dict, filename: str | None = None):
    fname = filename or f"{doc_type}_{source}.pdf".replace(" ", "_")
    return repo.insert_document(
        conn,
        tax_year=year,
        file_path=f"/tmp/{fname}",
        file_hash=f"hash_{year}_{doc_type}_{source}_{fname}_{len(fields)}",
        original_filename=fname,
        doc_type=doc_type,
        source=source,
        status="verified",
        extracted_json=json.dumps(fields),
        verified_at=f"{year + 1}-02-01T00:00:00",
    )


def _issues_by_code(conn, year: int) -> dict[str, list[dict]]:
    engine.evaluate(conn, year)
    grouped: dict[str, list[dict]] = {}
    for issue in engine.list_issues(conn, year):
        grouped.setdefault(issue["code"], []).append(issue)
    return grouped


# ---- Excess Social Security tax (Schedule 3 Line 11) -------------------

def test_excess_social_security_tax_across_multiple_w2s(tmp_path):
    conn = _make_db(tmp_path)
    try:
        _add_verified_doc(conn, 2025, "W-2", "Northstar Inc", {
            "wages_box1": 120000.0,
            "social_security_wages_box3": 120000.0,
            "social_security_tax_box4": 7440.0,
        })
        _add_verified_doc(conn, 2025, "W-2", "Beacon Labs", {
            "wages_box1": 105806.45,
            "social_security_wages_box3": 105806.45,
            "social_security_tax_box4": 6560.0,
        })
        issues = _issues_by_code(conn, 2025)
        assert "excess_social_security_tax" in issues
        msg = issues["excess_social_security_tax"][0]
        assert msg["severity"] == "warning"
        assert "Schedule 3 Line 11" in msg["title"]
        assert "$3,081.80" in msg["title"]
    finally:
        conn.close()


def test_excess_social_security_tax_single_w2_advises_employer_refund(tmp_path):
    conn = _make_db(tmp_path)
    try:
        _add_verified_doc(conn, 2025, "W-2", "Solo Corp", {
            "wages_box1": 190000.0,
            "social_security_wages_box3": 185483.87,
            "social_security_tax_box4": 11500.0,
        })
        issues = _issues_by_code(conn, 2025)
        assert "excess_social_security_tax" in issues
        msg = issues["excess_social_security_tax"][0]
        assert "Single W-2" in msg["title"]
        assert "W-2c" in msg["suggested_action"]
    finally:
        conn.close()


def test_social_security_at_exact_cap_does_not_fire(tmp_path):
    conn = _make_db(tmp_path)
    try:
        _add_verified_doc(conn, 2025, "W-2", "Exact Cap Co", {
            "wages_box1": 210000.0,
            "social_security_wages_box3": 176100.0,
            "social_security_tax_box4": 10918.20,
        })
        issues = _issues_by_code(conn, 2025)
        assert "excess_social_security_tax" not in issues
    finally:
        conn.close()


# ---- Additional Medicare Tax (Form 8959) & NIIT (Form 8960) ------------

def test_additional_medicare_and_niit_mfj_split_w2s(tmp_path):
    conn = _make_db(tmp_path, filing_status="married_filing_jointly")
    try:
        _add_verified_doc(conn, 2025, "W-2", "Employer One", {
            "wages_box1": 150000.0,
            "medicare_wages_box5": 150000.0,
        })
        _add_verified_doc(conn, 2025, "W-2", "Employer Two", {
            "wages_box1": 140000.0,
            "medicare_wages_box5": 140000.0,
        })
        _add_verified_doc(conn, 2025, "1099-DIV", "Example Brokerage", {
            "total_ordinary_dividends_box1a": 12000.0,
        })
        issues = _issues_by_code(conn, 2025)
        assert "additional_medicare_tax" in issues
        med = issues["additional_medicare_tax"][0]
        assert "$360.00" in med["title"]  # ($290k - $250k) * 0.9%
        assert "did not withhold" in med["detail"]

        assert "niit_threshold" in issues
        niit = issues["niit_threshold"][0]
        assert "$456.00" in niit["title"]  # $12,000 * 3.8%
    finally:
        conn.close()


def test_additional_medicare_and_niit_single_thresholds(tmp_path):
    conn = _make_db(tmp_path, filing_status="single")
    try:
        _add_verified_doc(conn, 2025, "W-2", "Single High Co", {
            "wages_box1": 220000.0,
            "medicare_wages_box5": 220000.0,
        })
        _add_verified_doc(conn, 2025, "1099-INT", "Example Savings", {
            "interest_income_box1": 5000.0,
        })
        issues = _issues_by_code(conn, 2025)
        assert "additional_medicare_tax" in issues
        assert "niit_threshold" in issues
    finally:
        conn.close()

    conn_low = _make_db(tmp_path, filing_status="single", year=2024)
    try:
        _add_verified_doc(conn_low, 2024, "W-2", "Single Mid Co", {
            "wages_box1": 180000.0,
            "medicare_wages_box5": 180000.0,
        })
        _add_verified_doc(conn_low, 2024, "1099-INT", "Example Savings", {
            "interest_income_box1": 5000.0,
        })
        issues = _issues_by_code(conn_low, 2024)
        assert "additional_medicare_tax" not in issues
        assert "niit_threshold" not in issues
    finally:
        conn_low.close()


# ---- Cash-basis payment-date year-boundary check -----------------------

def test_cash_basis_payment_date_year_boundary(tmp_path):
    conn = _make_db(tmp_path)
    try:
        _add_verified_doc(
            conn, 2025, "property_tax_statement", "Example County",
            {"total_tax_paid": 6400.0, "payment_date": "2026-01-12"},
            filename="prop_tax_paid_2026.pdf",
        )
        _add_verified_doc(
            conn, 2025, "charitable_receipt", "Example Relief Org",
            {"organization_name": "Example Relief Org", "donation_amount": 1500.0, "donation_date": "12/28/2024"},
            filename="charity_2024.pdf",
        )
        _add_verified_doc(
            conn, 2025, "vehicle_purchase", "Example Motors",
            {"make_model": "Sedan EV", "purchase_date": "2025-06-15", "sales_tax_paid": 2400.0},
            filename="vehicle_2025.pdf",
        )
        issues = _issues_by_code(conn, 2025)
        flagged = issues.get("payment_date_wrong_year", [])
        assert len(flagged) == 2
        titles = " | ".join(i["title"] for i in flagged)
        assert "2026" in titles
        assert "2024" in titles
        assert "Vehicle" not in titles
    finally:
        conn.close()


# ---- Form 1099-R Box 7 distribution code checks ------------------------

def test_1099r_box7_code_p_and_code_1(tmp_path):
    conn = _make_db(tmp_path)
    try:
        _add_verified_doc(conn, 2025, "1099-R", "Custodian Alpha", {
            "gross_distribution_box1": 7500.0,
            "taxable_amount_box2a": 500.0,
            "distribution_codes_box7": "PJ",
        })
        _add_verified_doc(conn, 2025, "1099-R", "Custodian Beta", {
            "gross_distribution_box1": 15000.0,
            "taxable_amount_box2a": 15000.0,
            "distribution_codes_box7": "1",
        })
        _add_verified_doc(conn, 2025, "1099-R", "Custodian Rollover", {
            "gross_distribution_box1": 40000.0,
            "taxable_amount_box2a": 0.0,
            "distribution_codes_box7": "G",
        })
        issues = _issues_by_code(conn, 2025)
        assert len(issues.get("form_1099r_code_p", [])) == 1
        assert "2024" in issues["form_1099r_code_p"][0]["title"]
        assert "1040-X" in issues["form_1099r_code_p"][0]["suggested_action"]

        assert len(issues.get("form_1099r_early_distribution", [])) == 1
        assert "Form 5329" in issues["form_1099r_early_distribution"][0]["detail"]
    finally:
        conn.close()


# ---- Combined HSA W-2 Box 12 Code W + Form 5498-SA ---------------------

def test_hsa_combined_w2_code_w_and_5498_sa(tmp_path):
    # 1. Single filer with W-2 Code W exceeding self-only + catch-up ($5,300 in 2025)
    conn_single = _make_db(tmp_path, filing_status="single")
    try:
        _add_verified_doc(conn_single, 2025, "W-2", "Acme Co", {
            "wages_box1": 95000.0,
            "box12_w_employer_hsa": 6000.0,
        })
        issues = _issues_by_code(conn_single, 2025)
        assert "hsa_over_limit" in issues
        assert "hsa_w2_5498_mismatch" not in issues
    finally:
        conn_single.close()

    # 2. MFJ matching W-2 Code W and 5498-SA Box 3 must NOT double-count
    conn_ok = _make_db(tmp_path, filing_status="married_filing_jointly")
    try:
        _add_verified_doc(conn_ok, 2025, "W-2", "Acme Co", {
            "wages_box1": 120000.0,
            "box12_w_employer_hsa": 7500.0,
        })
        _add_verified_doc(conn_ok, 2025, "5498-SA", "Example HSA", {
            "total_contributions_box3": 7500.0,
        })
        issues = _issues_by_code(conn_ok, 2025)
        assert "hsa_over_limit" not in issues
        assert "hsa_w2_5498_mismatch" not in issues
    finally:
        conn_ok.close()

    # 3. MFJ where W-2 Box 12 Code W > 5498-SA Box 3 triggers mismatch warning
    conn_mis = _make_db(tmp_path, filing_status="married_filing_jointly", year=2024)
    try:
        _add_verified_doc(conn_mis, 2024, "W-2", "Acme Co", {
            "wages_box1": 120000.0,
            "box12_w_employer_hsa": 7500.0,
        })
        _add_verified_doc(conn_mis, 2024, "5498-SA", "Example HSA", {
            "total_contributions_box3": 4000.0,
        })
        issues = _issues_by_code(conn_mis, 2024)
        assert "hsa_w2_5498_mismatch" in issues
        assert "hsa_over_limit" not in issues
    finally:
        conn_mis.close()
