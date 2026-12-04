"""Tests for dynamic 8-year window (current + last 7 years) and past-year filed tax return tracking."""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import checklist as checklist_builder
import pipeline
from db import connection, repository as repo
from extractors.validators import selectable_tax_years
from models import documents as doc_models
from models.profile import TaxProfile
from output import collect


def test_selectable_tax_years_returns_current_plus_last_seven_and_older_saved():
    years = selectable_tax_years(configured_years=[], today=date(2026, 6, 15))
    assert years == [2026, 2025, 2024, 2023, 2022, 2021, 2020, 2019]

    with_older = selectable_tax_years(configured_years=[2017, 2024], today=date(2026, 6, 15))
    assert with_older == [2026, 2025, 2024, 2023, 2022, 2021, 2020, 2019, 2017]


def test_filed_tax_return_schemas_and_category_folder():
    for dt in ("tax_return_federal", "tax_return_state", "irs_transcript"):
        assert dt in doc_models.DOC_TYPES
        assert doc_models.CATEGORY_FOR_DOC_TYPE[dt] == "returns"
        assert dt in doc_models.SCHEMA_FOR_DOC_TYPE
    assert pipeline.CATEGORY_FOLDER["returns"] == "00_Tax_Returns"

    fed = doc_models.FederalTaxReturn(
        tax_year=2022,
        filing_status="married_filing_jointly",
        adjusted_gross_income=185000.0,
        taxable_income=155000.0,
        total_tax=25400.0,
        total_payments=27000.0,
        refund_amount=1600.0,
        filed_date="2023-04-10",
    )
    assert fed.adjusted_gross_income == 185000.0

    state = doc_models.StateTaxReturn(
        tax_year=2022,
        state="CA",
        adjusted_gross_income=185000.0,
        total_tax=11200.0,
        amount_owed=400.0,
    )
    assert state.state == "CA"

    tr = doc_models.IRSTranscript(
        tax_year=2022,
        transcript_type="Return Transcript",
        adjusted_gross_income=185000.0,
        total_tax=25400.0,
        account_balance=0.0,
    )
    assert tr.account_balance == 0.0


def test_prior_year_archive_profile_builds_return_checklist_and_collects_packet(tmp_path):
    conn = connection.connect(tmp_path / "returns.db")
    connection.migrate(conn)
    try:
        archive_profile = TaxProfile(
            is_prior_year_archive=True,
            expect_federal_return=True,
            expect_state_return=True,
            state_code="wa",
            expect_irs_transcript=True,
        )
        items = checklist_builder.build(archive_profile)
        assert [i["doc_type"] for i in items] == [
            "tax_return_federal",
            "tax_return_state",
            "irs_transcript",
        ]
        assert all(i["category"] == "returns" for i in items)
        assert any("(WA)" in i["label"] for i in items)

        # Default TaxProfile() remains unaffected (zero return rows unless opted in).
        assert checklist_builder.build(TaxProfile()) == []

        repo.upsert_tax_year(conn, 2022, archive_profile)
        repo.replace_checklist(conn, 2022, items)

        doc_id = repo.insert_document(
            conn,
            tax_year=2022,
            file_path=str(tmp_path / "1040_2022.pdf"),
            file_hash="hash_1040_2022",
            original_filename="1040_2022.pdf",
            doc_type="tax_return_federal",
            source="IRS",
            status="verified",
            extracted_json=json.dumps({
                "adjusted_gross_income": 185000.0,
                "total_tax": 25400.0,
                "refund_amount": 1600.0,
                "filed_date": "2023-04-10",
            }),
            verified_at="2023-04-12T00:00:00",
        )
        matched = repo.match_checklist_item(conn, 2022, doc_id, "tax_return_federal", "IRS")
        assert matched is not None

        packet = collect.collect(conn, 2022)
        filed_blocks = packet["sections"]["filed_returns"]
        assert len(filed_blocks) == 1
        assert any("185,000.00" in val for _, val in filed_blocks[0]["entries"])
    finally:
        conn.close()


def test_years_api_exposes_current_plus_last_seven_years(tmp_path):
    from fastapi.testclient import TestClient
    import server

    server.startup(tmp_path)
    client = TestClient(server.app)

    resp = client.get("/years")
    assert resp.status_code == 200
    body = resp.json()
    cur = date.today().year
    assert body["current_year"] == cur
    assert body["years"][0] == cur
    assert body["years"][-1] == cur - 7
    assert len(body["years"]) == 8
    assert body["configured_years"] == []

    # Save a prior-year archive profile and verify 00_Tax_Returns folder is created.
    put = client.put(
        f"/years/{cur - 3}/profile",
        json={
            "profile": {
                "filing_status": "married_filing_jointly",
                "is_prior_year_archive": True,
                "expect_federal_return": True,
                "expect_state_return": False,
            }
        },
    )
    assert put.status_code == 200
    assert (tmp_path / "years" / str(cur - 3) / "00_Tax_Returns").is_dir()

    after = client.get("/years").json()
    assert (cur - 3) in after["configured_years"]
