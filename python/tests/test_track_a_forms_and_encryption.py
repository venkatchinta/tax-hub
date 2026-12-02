"""Tests for Track A: password-protected PDFs and expanded US tax form schemas."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import checklist as checklist_builder
import pipeline
from db import connection, repository as repo
from extractors import pdf_text, validators
from extractors.ollama_extractor import ExtractionResult, OllamaExtractor
from extractors.pdf_text import EncryptedPDFError
from models import documents as doc_models
from models.profile import BrokerageAccount, Employer, TaxProfile
from output import collect


def _make_encrypted_pdf(target: Path, text: str, password: str) -> Path:
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    doc.save(
        str(target),
        encryption=fitz.PDF_ENCRYPT_AES_256,
        user_pw=password,
        owner_pw=password + "_owner",
    )
    doc.close()
    return target


@pytest.fixture()
def env(tmp_path):
    conn = connection.connect(tmp_path / "app.db")
    connection.migrate(conn)
    profile = TaxProfile(
        employers=[Employer(name="Acme Corporation")],
        brokerages=[BrokerageAccount(institution="Example Broker", expects_1099_da=True)],
        has_k1=True,
        has_retirement_distributions=True,
        has_charitable_donations=True,
        purchased_vehicle=True,
    )
    repo.upsert_tax_year(conn, 2025, profile)
    repo.replace_checklist(conn, 2025, checklist_builder.build(profile))
    yield conn, tmp_path / "data"
    conn.close()


# ---- Encrypted PDF detection & in-memory unlock ------------------------

def test_encrypted_pdf_extract_text_lifecycle(tmp_path):
    pdf_path = _make_encrypted_pdf(
        tmp_path / "protected_w2.pdf",
        "Form W-2 Wage and Tax Statement 2025 Acme Corporation Box 1 Wages 150000.00",
        "test-unlock-42",
    )

    assert pdf_text.is_encrypted(pdf_path) is True

    with pytest.raises(EncryptedPDFError) as exc_missing:
        pdf_text.extract_text(pdf_path)
    assert exc_missing.value.wrong_password is False

    with pytest.raises(EncryptedPDFError) as exc_wrong:
        pdf_text.extract_text(pdf_path, password="not-the-password")
    assert exc_wrong.value.wrong_password is True

    extracted = pdf_text.extract_text(pdf_path, password="test-unlock-42")
    assert "Acme Corporation" in extracted
    assert "150000.00" in extracted


def test_pipeline_ingest_and_unlock_encrypted_pdf(env, tmp_path, monkeypatch):
    conn, data_root = env
    secret_pw = "demo-pdf-pass-99"
    staged = _make_encrypted_pdf(
        tmp_path / "w2_protected.pdf",
        "Form W-2 Wage and Tax Statement 2025 Acme Corporation Box 1 Wages 160000.00",
        secret_pw,
    )

    w2_fields = {
        "payer_name": "Acme Corporation",
        "employer_ein": "45-1234567",
        "tax_year": 2025,
        "wages_box1": 160000.0,
        "federal_tax_withheld_box2": 28000.0,
        "social_security_wages_box3": 160000.0,
        "social_security_tax_box4": 9920.0,
        "box12_d_401k": 15000.0,
        "box12_aa_roth_401k": 8500.0,
        "box12_w_employer_hsa": 3800.0,
    }
    monkeypatch.setattr(OllamaExtractor, "classify", lambda self, text: ("W-2", 0.96))
    monkeypatch.setattr(
        OllamaExtractor,
        "extract",
        lambda self, text, dt: ExtractionResult(
            doc_type=dt, fields=w2_fields, confidence=0.95, model_used="stub", raw_text=text
        ),
    )

    # 1. Uploading without password keeps the file and marks password required.
    locked = pipeline.ingest(conn, data_root, 2025, staged, "w2_protected.pdf")
    assert locked["status"] == "error"
    assert locked["extracted"]["_password_required"] is True
    assert "password-protected" in locked["verification_notes"].lower()
    assert Path(locked["file_path"]).exists()

    # 2. Wrong password raises EncryptedPDFError(wrong_password=True) without corrupting the doc.
    with pytest.raises(EncryptedPDFError) as exc_info:
        pipeline.reextract(conn, data_root, locked["id"], password="wrong")
    assert exc_info.value.wrong_password is True

    # 3. Correct password unlocks in memory, extracts fields, links checklist, and never persists password.
    unlocked = pipeline.reextract(conn, data_root, locked["id"], password=secret_pw)
    assert unlocked["status"] == "extracted"
    assert unlocked["doc_type"] == "W-2"
    assert unlocked["extracted"].get("_password_required") is None
    assert unlocked["extracted"]["box12_w_employer_hsa"] == 3800.0

    linked = [i for i in repo.list_checklist(conn, 2025) if i["document_id"] == unlocked["id"]]
    assert len(linked) == 1
    assert linked[0]["status"] == "received"

    # Verify the password never leaked into any stored column.
    row_dump = json.dumps(unlocked)
    assert secret_pw not in row_dump


# ---- Expanded form schemas, validators, checklist & packet output ------

def test_new_doc_types_registered_and_schemas_validate():
    for dt in ("1099-R", "1099-DA", "charitable_receipt", "vehicle_purchase"):
        assert dt in doc_models.DOC_TYPES
        assert dt in doc_models.CATEGORY_FOR_DOC_TYPE
        assert dt in doc_models.SCHEMA_FOR_DOC_TYPE

    r_doc = doc_models.Form1099R(
        payer_name="Sample Custodian",
        tax_year=2025,
        gross_distribution_box1=2600.0,
        taxable_amount_box2a=100.0,
        distribution_codes_box7="J, P",
    )
    assert r_doc.distribution_codes_box7 == "J, P"

    da_doc = doc_models.Form1099DA(
        payer_name="Example Exchange",
        tax_year=2025,
        short_term_proceeds=5000.0,
        basis_reported_to_irs=False,
    )
    assert da_doc.basis_reported_to_irs is False


def test_checklist_includes_new_optional_profile_items():
    profile = TaxProfile(
        brokerages=[BrokerageAccount(institution="Example Broker", expects_1099_da=True)],
        has_retirement_distributions=True,
        has_charitable_donations=True,
        purchased_vehicle=True,
    )
    types = {item["doc_type"] for item in checklist_builder.build(profile)}
    assert {"1099-DA", "1099-R", "charitable_receipt", "vehicle_purchase"} <= types

    # Defaults stay backward-compatible.
    minimal_types = {item["doc_type"] for item in checklist_builder.build(TaxProfile())}
    assert minimal_types == set()


def test_validators_for_new_forms_and_k1_signed_losses():
    # 1099-R code P + J and taxable > gross
    w_1099r = validators.validate(
        "1099-R",
        {"tax_year": 2025, "gross_distribution_box1": 1000.0, "taxable_amount_box2a": 1200.0, "distribution_codes_box7": "J, P"},
        2025,
    )
    assert any("1040-X" in w for w in w_1099r)
    assert any("Form 5329" in w for w in w_1099r)
    assert any("exceeds gross" in w for w in w_1099r)

    # 1099-DA unreported basis
    w_da = validators.validate(
        "1099-DA",
        {"tax_year": 2025, "short_term_proceeds": 4000.0, "basis_reported_to_irs": False},
        2025,
    )
    assert any("not reported to the IRS" in w for w in w_da)

    # Charitable receipt: non-deductible + wrong year + bad EIN
    w_charity = validators.validate(
        "charitable_receipt",
        {
            "tax_year": 2025,
            "organization_ein": "bad-ein",
            "donation_date": "2026-01-05",
            "donation_amount": 250.0,
            "tax_deductible": False,
        },
        2025,
    )
    assert any("not tax-deductible" in w for w in w_charity)
    assert any("2026" in w for w in w_charity)
    assert any("EIN format" in w for w in w_charity)

    # Vehicle purchase: non-U.S. VIN prefix + high sales tax
    w_vehicle = validators.validate(
        "vehicle_purchase",
        {
            "tax_year": 2025,
            "sale_price": 20000.0,
            "sales_tax_paid": 4000.0,
            "vin": "3FA6P0H79FR000001",
        },
        2025,
    )
    assert any("15%" in w for w in w_vehicle)
    assert any("non-U.S." in w for w in w_vehicle)

    # K-1 negative rental/QBI losses should NOT trigger false-positive negative warnings
    w_k1 = validators.validate(
        "K-1",
        {
            "tax_year": 2025,
            "entity_ein": "45-1234567",
            "ownership_percentage": 42.5,
            "rental_real_estate_income": -11500.0,
            "qbi_income_box20_z": -11500.0,
            "is_passive_activity": True,
        },
        2025,
    )
    assert w_k1 == []


def test_collect_includes_new_forms_and_formats_k1_percentage(env):
    conn, _ = env
    for idx, (doc_type, source, fields) in enumerate([
        ("1099-R", "Sample IRA", {"gross_distribution_box1": 2500.0, "taxable_amount_box2a": 100.0, "distribution_codes_box7": "J, P"}),
        ("1099-DA", "Example Broker", {"short_term_proceeds": 5000.0, "basis_reported_to_irs": False}),
        ("K-1", "Example Partnership LLC", {"ownership_percentage": 25.0, "rental_real_estate_income": -5000.0, "qbi_income_box20_z": -5000.0}),
        ("charitable_receipt", "Example Foundation", {"organization_name": "Example Foundation", "donation_amount": 500.0, "tax_deductible": True}),
        ("vehicle_purchase", "Example Motors", {"make_model": "2025 Compact SUV", "sales_tax_paid": 1650.0}),
    ]):
        repo.insert_document(
            conn,
            tax_year=2025,
            file_path=f"/tmp/doc_{idx}.pdf",
            file_hash=f"hash_{idx}",
            original_filename=f"doc_{idx}.pdf",
            doc_type=doc_type,
            source=source,
            status="verified",
            extracted_json=json.dumps(fields),
            verified_at="2026-02-01T00:00:00",
        )

    packet = collect.collect(conn, 2025)
    other_entries = {k: v for blk in packet["sections"]["other_income"] for k, v in blk["entries"]}
    cap_entries = {k: v for blk in packet["sections"]["capital_gains"] for k, v in blk["entries"]}
    home_entries = {k: v for blk in packet["sections"]["home"] for k, v in blk["entries"]}

    assert other_entries["Box 7 — Distribution code(s)"] == "J, P"
    assert other_entries["Ending ownership percentage"] == "25%"
    assert other_entries["Box 20 Code Z — Section 199A QBI"] == "$-5,000.00"
    assert cap_entries["Basis reported to IRS"] == "No"
    assert home_entries["Donation amount"] == "$500.00"
    assert home_entries["Sales tax paid"] == "$1,650.00"
