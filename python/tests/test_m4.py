"""Milestone 4 acceptance tests. Every evaluator is deterministic, so these
assert exact findings rather than counts alone."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import checklist as checklist_builder
import expenses
from crypto import ledger
from crypto.basis import rebuild
from db import connection, repository as repo
from issues import engine, snapshot as snap
from issues.evaluators import Context, run_all
from models.profile import (
    BrokerageAccount, Employer, PrimaryHome, RentalProperty, TaxProfile,
)

PROFILE = TaxProfile(
    employers=[Employer(name="Acme Corp")],
    brokerages=[BrokerageAccount(institution="Robinhood")],
    primary_home=PrimaryHome(mortgage_servicer="Chase"),
    rentals=[RentalProperty(label="Maple St", mortgage_servicer="Wells Fargo")],
    has_hsa=True,
    hsa_custodian="HealthEquity",
)


@pytest.fixture()
def db(tmp_path):
    conn = connection.connect(tmp_path / "app.db")
    connection.migrate(conn)
    for year in (2024, 2025):
        repo.upsert_tax_year(conn, year, PROFILE)
        repo.replace_checklist(conn, year, checklist_builder.build(PROFILE))
    expenses.ensure_properties(conn, 2025, ["Maple St"])
    expenses.ensure_properties(conn, 2024, ["Maple St"])
    yield conn
    conn.close()


def add_document(conn, year, doc_type, source, fields, status="verified"):
    doc_id = repo.insert_document(
        conn, tax_year=year, file_path=f"/tmp/{doc_type}_{year}_{source}.pdf",
        file_hash=f"h{year}{doc_type}{source}", original_filename=f"{doc_type}.pdf",
        doc_type=doc_type, source=source, status=status,
        extracted_json=json.dumps(fields),
        verified_at=f"{year + 1}-01-15T00:00:00" if status == "verified" else None,
    )
    item_id = repo.match_checklist_item(conn, year, doc_id, doc_type, source)
    if status == "verified" and item_id:
        repo.set_checklist_status_for_document(conn, doc_id, "verified")
    return doc_id


def codes(conn, year, **kwargs) -> set[str]:
    return {i["code"] for i in engine.list_issues(conn, year, **kwargs)}


def issue_with(conn, year, code) -> dict | None:
    return next((i for i in engine.list_issues(conn, year) if i["code"] == code), None)


# ---- migration ---------------------------------------------------------

def test_m4_tables_exist_and_migration_is_idempotent(db):
    version = connection.current_version(db)
    assert version >= 4
    assert connection.migrate(db) == version

    names = {r["name"] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "issues" in names
    assert "year_snapshots" in names


def test_m3_data_survives_the_m4_migration(tmp_path):
    conn = connection.connect(tmp_path / "old.db")
    from db.connection import MIGRATIONS_DIR

    for name in ("001_initial.sql", "002_rental_expenses.sql", "003_crypto.sql"):
        conn.executescript((MIGRATIONS_DIR / name).read_text())
    conn.commit()
    repo.upsert_tax_year(conn, 2025, TaxProfile())
    conn.execute(
        "INSERT INTO crypto_transactions(tax_year, occurred_at, kind, asset, quantity) "
        "VALUES (2025, '2025-01-01T00:00:00', 'buy', 'BTC', 1.0)"
    )
    conn.commit()
    assert connection.current_version(conn) == 3

    assert connection.migrate(conn) >= 4
    assert conn.execute("SELECT COUNT(*) c FROM crypto_transactions").fetchone()["c"] == 1
    conn.close()


# ---- snapshots ---------------------------------------------------------

def test_snapshot_captures_only_verified_documents(db):
    add_document(db, 2025, "W-2", "Acme Corp", {"wages_box1": 100000.0})
    add_document(db, 2025, "1099-INT", "Chase", {"interest_income_box1": 900.0}, status="extracted")

    payload = snap.build(db, 2025)
    types = {d["doc_type"] for d in payload["documents"]}
    assert types == {"W-2"}


def test_snapshot_tracks_only_meaningful_fields(db):
    add_document(db, 2025, "W-2", "Acme Corp", {
        "wages_box1": 100000.0, "employer_ein": "45-1234567", "payer_name": "Acme Corp",
    })
    doc = snap.build(db, 2025)["documents"][0]
    assert "wages_box1" in doc["fields"]
    assert "employer_ein" not in doc["fields"]  # not numeric, not tracked


def test_saved_snapshot_is_frozen_against_later_edits(db):
    add_document(db, 2024, "W-2", "Acme Corp", {"wages_box1": 100000.0})
    snap.save(db, 2024)

    db.execute(
        "UPDATE documents SET extracted_json = ? WHERE tax_year = 2024",
        (json.dumps({"wages_box1": 999999.0}),),
    )
    db.commit()

    frozen = snap.load(db, 2024)
    assert frozen["documents"][0]["fields"]["wages_box1"] == 100000.0


def test_snapshot_falls_back_to_live_data_when_never_saved(db):
    add_document(db, 2024, "W-2", "Acme Corp", {"wages_box1": 100000.0})
    live = snap.load(db, 2024)
    assert live["documents"][0]["fields"]["wages_box1"] == 100000.0


def test_snapshot_of_a_year_that_does_not_exist(db):
    assert snap.load(db, 1999) is None


# ---- missing documents -------------------------------------------------

def test_expected_but_missing_document_is_a_blocker(db):
    engine.evaluate(db, 2025)
    issue = issue_with(db, 2025, "missing_document")
    assert issue is not None
    assert issue["severity"] == "blocker"
    assert "Acme Corp" in issue["title"] or "W-2" in issue["title"]


def test_adding_the_document_resolves_the_issue(db):
    engine.evaluate(db, 2025)
    open_before = len([
        i for i in engine.list_issues(db, 2025) if i["code"] == "missing_document"
    ])

    add_document(db, 2025, "W-2", "Acme Corp", {"wages_box1": 100000.0})
    engine.evaluate(db, 2025)

    open_after = len([
        i for i in engine.list_issues(db, 2025) if i["code"] == "missing_document"
    ])
    assert open_after == open_before - 1


def test_unverified_document_blocks(db):
    add_document(db, 2025, "W-2", "Acme Corp", {"wages_box1": 100000.0}, status="extracted")
    engine.evaluate(db, 2025)
    issue = issue_with(db, 2025, "unverified_document")
    assert issue["severity"] == "blocker"
    assert issue["entity_type"] == "document"


def test_document_filed_last_year_but_not_this_year(db):
    """A 1099-NEC last year and nothing now is worth mentioning, even though the
    profile never expected one."""
    add_document(db, 2024, "1099-NEC", "Side Gig LLC", {"nonemployee_compensation_box1": 8000.0})
    snap.save(db, 2024)

    engine.evaluate(db, 2025)
    issue = issue_with(db, 2025, "missing_vs_prior_year")
    assert issue is not None
    assert "1099-NEC" in issue["title"]
    assert issue["severity"] == "warning"


def test_no_prior_year_means_no_prior_year_checks(db):
    engine.evaluate(db, 2025)
    assert "missing_vs_prior_year" not in codes(db, 2025)
    assert "yoy_delta" not in codes(db, 2025)


# ---- year-over-year ----------------------------------------------------

def test_large_wage_swing_is_flagged(db):
    add_document(db, 2024, "W-2", "Acme Corp", {"wages_box1": 100000.0})
    snap.save(db, 2024)
    add_document(db, 2025, "W-2", "Acme Corp", {"wages_box1": 40000.0})

    engine.evaluate(db, 2025)
    issue = issue_with(db, 2025, "yoy_delta")
    assert issue is not None
    assert "down" in issue["title"]
    assert "$100,000.00" in issue["detail"]
    assert "$40,000.00" in issue["detail"]


def test_small_swing_is_not_flagged(db):
    add_document(db, 2024, "W-2", "Acme Corp", {"wages_box1": 100000.0})
    snap.save(db, 2024)
    add_document(db, 2025, "W-2", "Acme Corp", {"wages_box1": 105000.0})

    engine.evaluate(db, 2025)
    assert "yoy_delta" not in codes(db, 2025)


def test_big_percentage_on_a_trivial_amount_is_ignored(db):
    """$20 to $60 is 200% but not worth anyone's attention."""
    add_document(db, 2024, "1099-INT", "Chase", {"interest_income_box1": 20.0})
    snap.save(db, 2024)
    add_document(db, 2025, "1099-INT", "Chase", {"interest_income_box1": 60.0})

    engine.evaluate(db, 2025)
    assert "yoy_delta" not in codes(db, 2025)


def test_yoy_matches_on_issuer_not_just_type(db):
    """Two employers must not be compared against each other."""
    add_document(db, 2024, "W-2", "Acme Corp", {"wages_box1": 100000.0})
    snap.save(db, 2024)
    add_document(db, 2025, "W-2", "Different Employer", {"wages_box1": 30000.0})

    engine.evaluate(db, 2025)
    assert "yoy_delta" not in codes(db, 2025)


def test_rental_expense_collapse_is_flagged(db):
    prop_2024 = db.execute(
        "SELECT id FROM properties WHERE tax_year = 2024"
    ).fetchone()["id"]
    prop_2025 = db.execute(
        "SELECT id FROM properties WHERE tax_year = 2025"
    ).fetchone()["id"]

    for year, prop, amount in ((2024, prop_2024, 8000.0), (2025, prop_2025, 1200.0)):
        txn_id = expenses.add_manual_transaction(
            db, year, prop, f"{year}-06-01", amount, "Annual expenses", category="repairs"
        )
        assert txn_id
    snap.save(db, 2024)

    engine.evaluate(db, 2025)
    issue = issue_with(db, 2025, "rental_yoy_swing")
    assert issue is not None
    assert "down" in issue["title"]
    assert "never imported" in issue["detail"]


# ---- cross-document consistency ---------------------------------------

def test_duplicate_documents_flagged(db):
    add_document(db, 2025, "W-2", "Acme Corp", {"wages_box1": 100000.0})
    repo.insert_document(
        db, tax_year=2025, file_path="/tmp/dupe.pdf", file_hash="dupe",
        original_filename="w2_corrected.pdf", doc_type="W-2", source="Acme Corp",
        status="verified", extracted_json=json.dumps({"wages_box1": 101000.0}),
    )
    engine.evaluate(db, 2025)
    issue = issue_with(db, 2025, "duplicate_document")
    assert issue is not None
    assert "double-count" in issue["detail"]


def test_missing_1098_when_the_profile_has_mortgages(db):
    engine.evaluate(db, 2025)
    issue = issue_with(db, 2025, "missing_1098")
    assert issue["severity"] == "blocker"
    assert "2 mortgage" in issue["title"]  # primary home plus the rental


def test_hsa_over_limit(db):
    add_document(db, 2025, "5498-SA", "HealthEquity", {"total_contributions_box3": 12000.0})
    engine.evaluate(db, 2025)
    assert issue_with(db, 2025, "hsa_over_limit") is not None


def test_mortgage_interest_counted_twice(db):
    add_document(db, 2025, "1098", "Wells Fargo", {"mortgage_interest_box1": 14000.0})
    prop = db.execute("SELECT id FROM properties WHERE tax_year = 2025").fetchone()["id"]
    expenses.add_manual_transaction(
        db, 2025, prop, "2025-03-01", 1200.0, "Mortgage payment interest portion",
        category="mortgage_interest",
    )
    engine.evaluate(db, 2025)
    issue = issue_with(db, 2025, "mortgage_interest_double_counted")
    assert issue["severity"] == "blocker"
    assert "line 12" in issue["detail"]


# ---- rental ------------------------------------------------------------

def test_unverified_transactions_block(db):
    prop = db.execute("SELECT id FROM properties WHERE tax_year = 2025").fetchone()["id"]
    db.execute(
        "INSERT INTO transactions(tax_year, property_id, transaction_date, amount, "
        "description, category, user_verified) VALUES (2025, ?, '2025-05-01', 250.0, "
        "'SOMETHING', 'repairs', 0)",
        (prop,),
    )
    db.commit()
    engine.evaluate(db, 2025)
    issue = issue_with(db, 2025, "unverified_transactions")
    assert issue["severity"] == "blocker"


def test_large_repair_suggests_capital_improvement(db):
    prop = db.execute("SELECT id FROM properties WHERE tax_year = 2025").fetchone()["id"]
    expenses.add_manual_transaction(
        db, 2025, prop, "2025-07-01", 9500.0, "Full bathroom redo", category="repairs"
    )
    engine.evaluate(db, 2025)
    issue = issue_with(db, 2025, "large_repair")
    assert issue is not None
    assert issue["entity_type"] == "transaction"
    assert "depreciated" in issue["detail"]


def test_small_repair_is_not_flagged(db):
    prop = db.execute("SELECT id FROM properties WHERE tax_year = 2025").fetchone()["id"]
    expenses.add_manual_transaction(
        db, 2025, prop, "2025-07-01", 180.0, "Fix a leak", category="repairs"
    )
    engine.evaluate(db, 2025)
    assert "large_repair" not in codes(db, 2025)


def test_rental_with_no_insurance_expense(db):
    prop = db.execute("SELECT id FROM properties WHERE tax_year = 2025").fetchone()["id"]
    expenses.add_manual_transaction(
        db, 2025, prop, "2025-07-01", 180.0, "Fix a leak", category="repairs"
    )
    engine.evaluate(db, 2025)
    missing = [
        i for i in engine.list_issues(db, 2025) if i["code"] == "rental_missing_category"
    ]
    titles = " ".join(i["title"] for i in missing)
    assert "insurance" in titles
    assert "property tax" in titles


# ---- crypto ------------------------------------------------------------

def test_unmatched_transfer_blocks(db):
    ledger.ensure_accounts(db, 2025, ["Coinbase"])
    db.execute(
        "INSERT INTO crypto_transactions(tax_year, occurred_at, kind, asset, quantity, "
        "usd_value) VALUES (2025, '2025-06-01T10:00:00+00:00', 'transfer_out', 'ETH', 5.0, 15000)"
    )
    db.commit()
    engine.evaluate(db, 2025)
    issue = issue_with(db, 2025, "unmatched_transfer")
    assert issue["severity"] == "blocker"
    assert "looks like a sale" in issue["detail"]


def test_missing_crypto_price_blocks(db):
    db.execute(
        "INSERT INTO crypto_transactions(tax_year, occurred_at, kind, asset, quantity, "
        "needs_price) VALUES (2025, '2025-06-01T10:00:00+00:00', 'sell', 'BTC', 0.5, 1)"
    )
    db.commit()
    engine.evaluate(db, 2025)
    assert issue_with(db, 2025, "crypto_missing_price")["severity"] == "blocker"


def test_zero_basis_disposal_is_flagged(db):
    txn = db.execute(
        "INSERT INTO crypto_transactions(tax_year, occurred_at, kind, asset, quantity, "
        "usd_value) VALUES (2025, '2025-06-01T10:00:00+00:00', 'sell', 'DOGE', 1000, 500)"
    ).lastrowid
    db.execute(
        "INSERT INTO crypto_disposals(tax_year, transaction_id, asset, quantity, disposed_at, "
        "proceeds_usd, cost_basis_usd, gain_loss_usd, term) "
        "VALUES (2025, ?, 'DOGE', 1000, '2025-06-01T10:00:00+00:00', 500, 0, 500, 'short')",
        (txn,),
    )
    db.commit()
    engine.evaluate(db, 2025)
    issue = issue_with(db, 2025, "zero_basis_disposal")
    assert "overstates your tax" in issue["detail"]


def test_sales_recorded_but_basis_never_computed(db):
    db.execute(
        "INSERT INTO crypto_transactions(tax_year, occurred_at, kind, asset, quantity, "
        "usd_value, user_verified) VALUES (2025, '2025-06-01T10:00:00+00:00', 'sell', "
        "'BTC', 0.5, 30000, 1)"
    )
    db.commit()
    engine.evaluate(db, 2025)
    assert issue_with(db, 2025, "crypto_not_computed")["severity"] == "blocker"


# ---- engine behaviour --------------------------------------------------

def test_evaluation_is_idempotent(db):
    add_document(db, 2025, "W-2", "Acme Corp", {"wages_box1": 100000.0}, status="extracted")

    first = engine.evaluate(db, 2025)
    second = engine.evaluate(db, 2025)

    assert second["created"] == 0
    assert second["open_total"] == first["open_total"]
    assert db.execute(
        "SELECT COUNT(*) c FROM issues WHERE tax_year = 2025 AND code = 'unverified_document'"
    ).fetchone()["c"] == 1


def test_dismissal_survives_re_evaluation(db):
    engine.evaluate(db, 2025)
    issue = issue_with(db, 2025, "missing_1098")
    engine.dismiss(db, issue["id"], "Paid it off, no 1098 this year")

    engine.evaluate(db, 2025)

    row = db.execute("SELECT * FROM issues WHERE id = ?", (issue["id"],)).fetchone()
    assert row["status"] == "dismissed"
    assert row["dismiss_reason"] == "Paid it off, no 1098 this year"
    assert "missing_1098" not in codes(db, 2025)


def test_dismissed_issue_can_be_reopened(db):
    engine.evaluate(db, 2025)
    issue = issue_with(db, 2025, "missing_1098")
    engine.dismiss(db, issue["id"])
    engine.reopen(db, issue["id"])
    assert "missing_1098" in codes(db, 2025)


def test_resolved_issue_reopens_if_the_problem_returns(db):
    doc_id = add_document(db, 2025, "W-2", "Acme Corp", {"wages_box1": 100000.0}, status="extracted")
    engine.evaluate(db, 2025)
    assert "unverified_document" in codes(db, 2025)

    repo.update_document(db, doc_id, status="verified")
    engine.evaluate(db, 2025)
    assert "unverified_document" not in codes(db, 2025)

    repo.update_document(db, doc_id, status="extracted")
    result = engine.evaluate(db, 2025)
    assert "unverified_document" in codes(db, 2025)
    assert result["created"] == 0  # reopened, not duplicated


def test_a_broken_evaluator_does_not_hide_the_others(db, monkeypatch):
    from issues import evaluators

    def explode(ctx):
        raise RuntimeError("boom")
        yield  # pragma: no cover

    monkeypatch.setattr(evaluators, "REGISTRY", [explode, evaluators.missing_expected_documents])
    findings = run_all(db, 2025)

    assert any(f.code == "evaluator_error" for f in findings)
    assert any(f.code == "missing_document" for f in findings)


def test_filtering(db):
    add_document(db, 2025, "W-2", "Acme Corp", {"wages_box1": 100000.0}, status="extracted")
    engine.evaluate(db, 2025)

    blockers = engine.list_issues(db, 2025, severity="blocker")
    assert blockers and all(i["severity"] == "blocker" for i in blockers)

    crypto = engine.list_issues(db, 2025, category="crypto")
    assert all(i["category"] == "crypto" for i in crypto)


def test_entity_issues_for_inline_callouts(db):
    doc_id = add_document(
        db, 2025, "W-2", "Acme Corp", {"wages_box1": 100000.0}, status="extracted"
    )
    engine.evaluate(db, 2025)

    attached = engine.for_entity(db, "document", doc_id)
    assert len(attached) == 1
    assert attached[0]["code"] == "unverified_document"


# ---- readiness gate ----------------------------------------------------

def test_gate_is_closed_while_blockers_remain(db):
    engine.evaluate(db, 2025)
    gate = engine.readiness(db, 2025)
    assert gate["ready"] is False
    assert gate["blocked_by"] > 0


def test_gate_opens_when_everything_is_verified(db):
    for doc_type, source, fields in [
        ("W-2", "Acme Corp", {"wages_box1": 100000.0}),
        ("1099-B", "Robinhood", {"short_term_proceeds": 5000.0}),
        ("1099-DIV", "Robinhood", {"total_ordinary_dividends_box1a": 800.0}),
        ("1098", "Chase", {"mortgage_interest_box1": 9000.0}),
        ("property_tax_statement", "King County", {"total_tax_paid": 4000.0}),
        ("1098", "Wells Fargo", {"mortgage_interest_box1": 14000.0}),
        ("property_tax_statement", "Maple St", {"total_tax_paid": 3400.0}),
        ("insurance_statement", "Maple St", {"total_premium_paid": 1240.0}),
        ("5498-SA", "HealthEquity", {"total_contributions_box3": 4000.0}),
        ("1099-SA", "HealthEquity", {"gross_distribution_box1": 500.0}),
    ]:
        add_document(db, 2025, doc_type, source, fields)

    engine.evaluate(db, 2025)
    gate = engine.readiness(db, 2025)

    assert gate["blockers"] == 0, [i["title"] for i in engine.list_issues(db, 2025)]
    assert gate["documents"]["verified"] == gate["documents"]["expected"]
    assert gate["ready"] is True


def test_warnings_alone_do_not_block(db):
    db.execute("DELETE FROM checklist_items WHERE tax_year = 2025")
    db.execute(
        "INSERT INTO checklist_items(tax_year, category, doc_type, label, status) "
        "VALUES (2025, 'income', 'W-2', 'W-2 from Acme Corp', 'verified')"
    )
    db.execute("UPDATE tax_years SET profile_json = ? WHERE year = 2025",
               (TaxProfile(employers=[Employer(name="Acme Corp")]).model_dump_json(),))
    db.commit()

    add_document(db, 2024, "1099-NEC", "Side Gig LLC", {"nonemployee_compensation_box1": 8000.0})
    snap.save(db, 2024)

    engine.evaluate(db, 2025)
    gate = engine.readiness(db, 2025)
    assert gate["warnings"] > 0
    assert gate["blockers"] == 0
    assert gate["ready"] is True


def test_dismissing_a_blocker_opens_the_gate(db):
    db.execute("DELETE FROM checklist_items WHERE tax_year = 2025")
    db.execute(
        "INSERT INTO checklist_items(tax_year, category, doc_type, label, status) "
        "VALUES (2025, 'income', 'W-2', 'W-2 from Acme Corp', 'verified')"
    )
    db.commit()

    engine.evaluate(db, 2025)
    for issue in engine.list_issues(db, 2025, severity="blocker"):
        engine.dismiss(db, issue["id"], "Reviewed and accepted")

    assert engine.readiness(db, 2025)["ready"] is True
