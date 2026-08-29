"""Milestone 1 acceptance tests. These run without Ollama installed."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import checklist as checklist_builder
from db import connection, repository as repo
from embeddings.service import EmbeddingService
from extractors import validators
from models.profile import BrokerageAccount, Employer, PrimaryHome, RentalProperty, TaxProfile


@pytest.fixture()
def db(tmp_path):
    conn = connection.connect(tmp_path / "test.db")
    connection.migrate(conn)
    yield conn
    conn.close()


@pytest.fixture()
def profile():
    return TaxProfile(
        filing_status="married_filing_jointly",
        employers=[Employer(name="Acme Corp")],
        brokerages=[
            BrokerageAccount(institution="Robinhood"),
            BrokerageAccount(institution="Fidelity", expects_1099_int=True),
        ],
        primary_home=PrimaryHome(address="1 Main St", mortgage_servicer="Chase"),
        rentals=[RentalProperty(label="Maple St", mortgage_servicer="Wells Fargo", has_hoa=True)],
        has_hsa=True,
        hsa_custodian="HealthEquity",
        has_crypto=True,
        crypto_exchanges=["Coinbase"],
    )


# ---- schema ------------------------------------------------------------

def test_migration_is_idempotent(tmp_path):
    conn = connection.connect(tmp_path / "a.db")
    first = connection.migrate(conn)
    assert first >= 1
    assert connection.migrate(conn) == first  # running twice must not fail or re-apply


def test_core_tables_exist(db):
    names = {r["name"] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table in ("documents", "checklist_items", "tax_years", "transactions", "settings"):
        assert table in names


# ---- checklist ---------------------------------------------------------

def test_checklist_reflects_profile(profile):
    items = checklist_builder.build(profile)
    labels = [i["label"] for i in items]
    assert any("W-2 from Acme Corp" in x for x in labels)
    assert any("1099-B from Robinhood" in x for x in labels)
    assert any("1099-INT from Fidelity" in x for x in labels)
    assert any("Maple St" in x for x in labels)
    assert any("5498-SA" in x for x in labels)
    assert sum(1 for i in items if i["category"] == "rental") == 4  # 1098, tax, insurance, HOA


def test_checklist_regeneration_preserves_links(db, profile):
    repo.upsert_tax_year(db, 2025, profile)
    repo.replace_checklist(db, 2025, checklist_builder.build(profile))

    doc_id = repo.insert_document(
        db, tax_year=2025, file_path="/tmp/w2.pdf", file_hash="h1",
        original_filename="w2.pdf", doc_type="W-2", source="Acme Corp", status="extracted",
    )
    repo.match_checklist_item(db, 2025, doc_id, "W-2", "Acme Corp")

    profile.has_student_loans = True
    repo.replace_checklist(db, 2025, checklist_builder.build(profile))

    linked = [i for i in repo.list_checklist(db, 2025) if i["document_id"] == doc_id]
    assert len(linked) == 1
    assert linked[0]["status"] == "received"


def test_readiness_math(db, profile):
    repo.upsert_tax_year(db, 2025, profile)
    repo.replace_checklist(db, 2025, checklist_builder.build(profile))
    before = repo.readiness(db, 2025)
    assert before["readiness_pct"] == 0
    assert before["outstanding"] == before["expected"]

    doc_id = repo.insert_document(
        db, tax_year=2025, file_path="/tmp/w2.pdf", file_hash="h2",
        original_filename="w2.pdf", doc_type="W-2", source="Acme Corp", status="verified",
    )
    repo.match_checklist_item(db, 2025, doc_id, "W-2", "Acme Corp")
    repo.set_checklist_status_for_document(db, doc_id, "verified")
    assert repo.readiness(db, 2025)["verified"] == 1


def test_issuer_match_picks_right_row(db, profile):
    repo.upsert_tax_year(db, 2025, profile)
    repo.replace_checklist(db, 2025, checklist_builder.build(profile))
    doc_id = repo.insert_document(
        db, tax_year=2025, file_path="/tmp/x.pdf", file_hash="h3",
        original_filename="x.pdf", doc_type="1098", source="Wells Fargo Home Mortgage",
        status="extracted",
    )
    item_id = repo.match_checklist_item(db, 2025, doc_id, "1098", "Wells Fargo Home Mortgage")
    matched = next(i for i in repo.list_checklist(db, 2025) if i["id"] == item_id)
    assert "Maple St" in matched["label"]  # rental 1098, not the primary home one


# ---- validators --------------------------------------------------------

def test_w2_social_security_check():
    warnings = validators.validate(
        "W-2",
        {"wages_box1": 100_000, "social_security_wages_box3": 100_000, "social_security_tax_box4": 500},
        2025,
    )
    assert any("Social Security" in w for w in warnings)


def test_w2_passes_when_consistent():
    warnings = validators.validate(
        "W-2",
        {"wages_box1": 100_000, "social_security_wages_box3": 100_000, "social_security_tax_box4": 6200},
        2025,
    )
    assert warnings == []


def test_wrong_year_flagged():
    warnings = validators.validate("W-2", {"tax_year": 2023, "wages_box1": 50_000}, 2025)
    assert any("2023" in w for w in warnings)


def test_qualified_dividends_cannot_exceed_total():
    warnings = validators.validate(
        "1099-DIV",
        {"total_ordinary_dividends_box1a": 100.0, "qualified_dividends_box1b": 250.0},
        2025,
    )
    assert any("Qualified dividends" in w for w in warnings)


def test_yoy_swing_flagged():
    warnings = validators.validate(
        "1098", {"mortgage_interest_box1": 4000.0}, 2025, {"mortgage_interest_box1": 12000.0}
    )
    assert any("down" in w for w in warnings)


def test_bad_ein_flagged():
    warnings = validators.validate("W-2", {"employer_ein": "not-an-ein"}, 2025)
    assert any("EIN" in w for w in warnings)


# ---- embeddings degradation -------------------------------------------

def test_app_works_without_embedding_model(db):
    """Acceptance criterion 1: everything functions with embeddings disabled."""
    service = EmbeddingService(db)
    service._model_present = False
    assert service.enabled() is False
    assert service.embed("anything") is None
    assert service.upsert_document(1, "text") is False
    assert service.suggest_category("HOME DEPOT", 42.0) is None


def test_search_falls_back_to_like(db, profile):
    repo.upsert_tax_year(db, 2025, profile)
    repo.insert_document(
        db, tax_year=2025, file_path="/tmp/r.pdf", file_hash="h4",
        original_filename="roof_invoice.pdf", doc_type="unknown", source="Bob's Roofing",
        status="extracted", raw_text="replaced the roof shingles",
    )
    service = EmbeddingService(db)
    service._model_present = False
    results = service.search_documents("roof", 2025, 5)
    assert len(results) == 1
    assert results[0]["original_filename"] == "roof_invoice.pdf"


def test_vec_tables_created_when_extension_available(db):
    if not connection.vec_available():
        pytest.skip("sqlite-vec not loadable here")
    names = {r["name"] for r in db.execute("SELECT name FROM sqlite_master")}
    assert "vec_documents" in names
    assert "vec_transactions" in names


def test_embedding_roundtrip_and_dedup(db, monkeypatch):
    """Vector write, unchanged-text skip, and cascade delete."""
    if not connection.vec_available():
        pytest.skip("sqlite-vec not loadable here")

    repo.upsert_tax_year(db, 2025, TaxProfile())
    doc_id = repo.insert_document(
        db, tax_year=2025, file_path="/tmp/a.pdf", file_hash="h5",
        original_filename="a.pdf", doc_type="W-2", source="Acme", status="extracted",
    )

    calls = {"n": 0}

    def fake_embed(text):
        calls["n"] += 1
        return [0.1] * connection.EMBED_DIM

    service = EmbeddingService(db)
    service._model_present = True
    monkeypatch.setattr(service, "embed", fake_embed)

    assert service.upsert_document(doc_id, "some text") is True
    assert calls["n"] == 1
    assert service.upsert_document(doc_id, "some text") is False  # unchanged, no model call
    assert calls["n"] == 1

    count = db.execute("SELECT COUNT(*) c FROM vec_documents WHERE document_id = ?", (doc_id,)).fetchone()["c"]
    assert count == 1

    service.delete_document(doc_id)
    assert db.execute("SELECT COUNT(*) c FROM vec_documents").fetchone()["c"] == 0
    assert db.execute("SELECT COUNT(*) c FROM document_embeddings_meta").fetchone()["c"] == 0


# ---- documents ---------------------------------------------------------

def test_hash_dedupe(db, profile):
    repo.upsert_tax_year(db, 2025, profile)
    repo.insert_document(
        db, tax_year=2025, file_path="/tmp/a.pdf", file_hash="same",
        original_filename="a.pdf", doc_type="W-2", source="Acme", status="extracted",
    )
    assert repo.find_by_hash(db, "same") is not None
    assert repo.find_by_hash(db, "different") is None


def test_prior_year_lookup(db, profile):
    repo.upsert_tax_year(db, 2024, profile)
    repo.upsert_tax_year(db, 2025, profile)
    repo.insert_document(
        db, tax_year=2024, file_path="/tmp/p.pdf", file_hash="h6",
        original_filename="p.pdf", doc_type="1098", source="Chase", status="verified",
        extracted_json=json.dumps({"mortgage_interest_box1": 12000.0}),
        verified_at="2025-01-01T00:00:00",
    )
    prior = repo.prior_year_fields(db, 2025, "1098", "Chase")
    assert prior["mortgage_interest_box1"] == 12000.0
