"""End-to-end ingestion test against the synthetic fixtures.

The model layer is stubbed so this runs without Ollama, but everything else —
hashing, text extraction, validation, file placement, checklist linking — is real.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import checklist as checklist_builder
import pipeline
from db import connection, repository as repo
from extractors.ollama_extractor import ExtractionResult, OllamaExtractor
from models.profile import Employer, PrimaryHome, RentalProperty, TaxProfile

FIXTURES = Path(__file__).parent.parent.parent / "fixtures" / "synthetic"

W2_FIELDS = {
    "payer_name": "Acme Corporation",
    "employer_ein": "45-1234567",
    "tax_year": 2025,
    "wages_box1": 184320.00,
    "federal_tax_withheld_box2": 38907.44,
    "social_security_wages_box3": 168600.00,
    "social_security_tax_box4": 10453.20,
}

BAD_W2_FIELDS = {
    "payer_name": "Testcorp LLC",
    "employer_ein": "99-8887777",
    "tax_year": 2025,
    "wages_box1": 95000.00,
    "social_security_wages_box3": 95000.00,
    "social_security_tax_box4": 450.00,  # should be ~5890
}


@pytest.fixture()
def env(tmp_path):
    conn = connection.connect(tmp_path / "app.db")
    connection.migrate(conn)
    profile = TaxProfile(
        employers=[Employer(name="Acme Corporation"), Employer(name="Testcorp LLC")],
        primary_home=PrimaryHome(mortgage_servicer="Chase"),
        rentals=[RentalProperty(label="Maple St", mortgage_servicer="Wells Fargo")],
    )
    repo.upsert_tax_year(conn, 2025, profile)
    repo.replace_checklist(conn, 2025, checklist_builder.build(profile))
    yield conn, tmp_path / "data"
    conn.close()


def stub_models(monkeypatch, doc_type: str, fields: dict):
    monkeypatch.setattr(OllamaExtractor, "classify", lambda self, text: (doc_type, 0.95))
    monkeypatch.setattr(
        OllamaExtractor,
        "extract",
        lambda self, text, dt: ExtractionResult(
            doc_type=dt, fields=fields, confidence=0.9,
            model_used="stub", raw_text=text[:10_000],
        ),
    )


def stage(tmp_path: Path, fixture: str) -> Path:
    staged = tmp_path / f"staged_{fixture}"
    shutil.copy(FIXTURES / fixture, staged)
    return staged


@pytest.mark.skipif(not FIXTURES.exists(), reason="run scripts/make_fixtures.py first")
def test_full_ingest(env, tmp_path, monkeypatch):
    conn, data_root = env
    stub_models(monkeypatch, "W-2", W2_FIELDS)

    doc = pipeline.ingest(conn, data_root, 2025, stage(tmp_path, "w2_acme_2025.pdf"), "w2_acme_2025.pdf")

    assert doc["status"] == "extracted"
    assert doc["doc_type"] == "W-2"
    assert doc["source"] == "Acme Corporation"
    assert doc["extracted"]["wages_box1"] == 184320.00
    assert doc["raw_text"] and "Wages" in doc["raw_text"]

    # Filed into the right category folder under a canonical name
    filed = Path(doc["file_path"])
    assert filed.exists()
    assert filed.parent.name == "01_Income"
    assert "Acme" in filed.name

    # Linked to the matching checklist row, which now reads as received
    linked = [i for i in repo.list_checklist(conn, 2025) if i["document_id"] == doc["id"]]
    assert len(linked) == 1
    assert linked[0]["status"] == "received"
    assert "Acme Corporation" in linked[0]["label"]

    # A clean W-2 produces no validator warnings
    assert not doc["verification_notes"]


@pytest.mark.skipif(not FIXTURES.exists(), reason="run scripts/make_fixtures.py first")
def test_validator_catches_bad_w2(env, tmp_path, monkeypatch):
    conn, data_root = env
    stub_models(monkeypatch, "W-2", BAD_W2_FIELDS)

    doc = pipeline.ingest(
        conn, data_root, 2025, stage(tmp_path, "w2_inconsistent_2025.pdf"), "w2_inconsistent_2025.pdf"
    )
    assert "Social Security" in doc["verification_notes"]


@pytest.mark.skipif(not FIXTURES.exists(), reason="run scripts/make_fixtures.py first")
def test_same_file_twice_is_not_reingested(env, tmp_path, monkeypatch):
    conn, data_root = env
    stub_models(monkeypatch, "W-2", W2_FIELDS)

    first = pipeline.ingest(conn, data_root, 2025, stage(tmp_path, "w2_acme_2025.pdf"), "w2.pdf")
    second = pipeline.ingest(conn, data_root, 2025, stage(tmp_path, "w2_acme_2025.pdf"), "w2_copy.pdf")

    assert second["id"] == first["id"]
    assert second.get("already_ingested") is True
    assert len(repo.list_documents(conn, 2025)) == 1


@pytest.mark.skipif(not FIXTURES.exists(), reason="run scripts/make_fixtures.py first")
def test_rental_1098_lands_in_rental_folder(env, tmp_path, monkeypatch):
    conn, data_root = env
    stub_models(
        monkeypatch,
        "1098",
        {"payer_name": "Wells Fargo Home Mortgage", "tax_year": 2025,
         "mortgage_interest_box1": 14208.31, "outstanding_principal_box2": 382500.00},
    )
    doc = pipeline.ingest(
        conn, data_root, 2025, stage(tmp_path, "1098_wellsfargo_2025.pdf"), "1098_wf.pdf"
    )
    assert Path(doc["file_path"]).parent.name == "02_Primary_Home"

    linked = [i for i in repo.list_checklist(conn, 2025) if i["document_id"] == doc["id"]]
    assert "Maple St" in linked[0]["label"]  # issuer match beat the primary-home row


@pytest.mark.skipif(not FIXTURES.exists(), reason="run scripts/make_fixtures.py first")
def test_verify_then_yoy_check_fires(env, tmp_path, monkeypatch):
    """A verified prior-year figure should drive the year-over-year warning."""
    conn, data_root = env
    profile = repo.get_profile(conn, 2025)
    repo.upsert_tax_year(conn, 2024, profile)

    repo.insert_document(
        conn, tax_year=2024, file_path="/tmp/prior.pdf", file_hash="prior-hash",
        original_filename="prior.pdf", doc_type="1098", source="Wells Fargo Home Mortgage",
        status="verified", verified_at="2025-01-15T00:00:00",
        extracted_json='{"mortgage_interest_box1": 28000.0}',
    )

    stub_models(
        monkeypatch, "1098",
        {"payer_name": "Wells Fargo Home Mortgage", "tax_year": 2025, "mortgage_interest_box1": 14208.31},
    )
    doc = pipeline.ingest(
        conn, data_root, 2025, stage(tmp_path, "1098_wellsfargo_2025.pdf"), "1098.pdf"
    )
    assert "down" in doc["verification_notes"]


@pytest.mark.skipif(not FIXTURES.exists(), reason="run scripts/make_fixtures.py first")
def test_unreadable_file_is_recorded_not_dropped(env, tmp_path, monkeypatch):
    """A file with no text layer still produces a reviewable record."""
    conn, data_root = env
    empty = tmp_path / "blank.pdf"
    empty.write_bytes(b"%PDF-1.4\n%%EOF\n")

    monkeypatch.setattr(OllamaExtractor, "read_text", lambda self, path: ("", False))

    doc = pipeline.ingest(conn, data_root, 2025, empty, "blank.pdf")
    assert doc["status"] == "error"
    assert "No text" in doc["verification_notes"]
    assert Path(doc["file_path"]).exists()  # file is kept, not discarded
