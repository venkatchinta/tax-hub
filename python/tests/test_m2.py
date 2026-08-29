"""Milestone 2 acceptance tests. No Ollama required — the model layer is stubbed."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import checklist as checklist_builder
import csv_import
import expenses
import receipts as receipts_module
import rules as rules_engine
from classifiers import transaction_classifier
from db import connection, repository as repo
from embeddings.service import EmbeddingService
from models import schedule_e
from models.profile import RentalProperty, TaxProfile

CHASE_CSV = """Transaction Date,Post Date,Description,Category,Type,Amount
04/12/2025,04/13/2025,HOME DEPOT #4471 SEATTLE WA,Home,Sale,-247.83
04/15/2025,04/16/2025,SEATTLE CITY LIGHT,Utilities,Sale,-142.50
04/18/2025,04/19/2025,SQ *BOBS PLUMBING 04/18,Home,Sale,-680.00
04/22/2025,04/23/2025,PAYMENT THANK YOU,Payment,Payment,500.00
"""

BANK_CSV = """Date,Description,Debit,Credit
2025/05/02,ACME PROPERTY MGMT FEE,185.00,
2025/05/09,ROOF MASTERS LLC INVOICE 8821,14500.00,
2025/05/14,RENT DEPOSIT TENANT,,2400.00
"""

WEIRD_DATES_CSV = """date,memo,amount
Jun 03, 2025,STATE FARM LANDLORD POLICY,1240.00
2025-06-11,LAWN CARE MONTHLY,95.00
"""


@pytest.fixture()
def env(tmp_path):
    conn = connection.connect(tmp_path / "app.db")
    connection.migrate(conn)
    profile = TaxProfile(rentals=[RentalProperty(label="Maple St")])
    repo.upsert_tax_year(conn, 2025, profile)
    repo.replace_checklist(conn, 2025, checklist_builder.build(profile))
    props = expenses.ensure_properties(conn, 2025, ["Maple St"])
    yield conn, tmp_path / "data", props[0]["id"]
    conn.close()


def by_vendor(conn, needle: str) -> dict:
    """Find a transaction whose vendor contains `needle`."""
    rows = expenses.list_transactions(conn, 2025)["transactions"]
    return next(r for r in rows if needle.upper() in (r["vendor"] or "").upper())


def stub_classifier(monkeypatch, mapping: dict[str, tuple[str, float]]):
    """Map a substring of the description to (category, confidence)."""
    def fake(transactions):
        out = []
        for txn in transactions:
            text = f"{txn.get('vendor', '')} {txn.get('description', '')}".upper()
            category, confidence = "unclear_needs_review", 0.0
            for needle, (cat, conf) in mapping.items():
                if needle.upper() in text:
                    category, confidence = cat, conf
                    break
            cat, conf, review = transaction_classifier._apply_thresholds(category, confidence)
            out.append({
                "id": txn["id"], "category": cat, "sub_label": None,
                "confidence": conf, "needs_review": review, "suggestion_source": "llm",
            })
        return out
    monkeypatch.setattr(transaction_classifier, "classify_batch", fake)


# ---- migration ---------------------------------------------------------

def test_m2_tables_exist_and_migration_is_idempotent(env):
    conn, _, _ = env
    version = connection.current_version(conn)
    assert version >= 2
    assert connection.migrate(conn) == version

    names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table in ("schedule_e_categories", "properties", "expense_rules", "receipts"):
        assert table in names


def test_categories_seeded(env):
    conn, _, _ = env
    count = conn.execute("SELECT COUNT(*) c FROM schedule_e_categories").fetchone()["c"]
    assert count == len(schedule_e.CATEGORIES) == 18


def test_m1_data_survives_migration(tmp_path):
    """A v1 database must upgrade without losing documents."""
    conn = connection.connect(tmp_path / "old.db")
    from db.connection import MIGRATIONS_DIR
    conn.executescript((MIGRATIONS_DIR / "001_initial.sql").read_text())
    conn.commit()
    repo.upsert_tax_year(conn, 2025, TaxProfile())
    repo.insert_document(
        conn, tax_year=2025, file_path="/tmp/w2.pdf", file_hash="keepme",
        original_filename="w2.pdf", doc_type="W-2", source="Acme", status="verified",
    )
    assert connection.current_version(conn) == 1

    assert connection.migrate(conn) >= 2
    assert repo.find_by_hash(conn, "keepme") is not None
    conn.close()


# ---- CSV parsing -------------------------------------------------------

def test_detects_chase_columns():
    mapping = csv_import.detect_mapping(
        ["Transaction Date", "Post Date", "Description", "Category", "Type", "Amount"]
    )
    assert mapping["date"] == "Transaction Date"
    assert mapping["description"] == "Description"
    assert mapping["amount"] == "Amount"


def test_detects_debit_credit_columns():
    mapping = csv_import.detect_mapping(["Date", "Description", "Debit", "Credit"])
    assert mapping["debit"] == "Debit"
    assert mapping["credit"] == "Credit"
    assert mapping["amount"] is None


def test_missing_date_column_is_a_clear_error():
    with pytest.raises(csv_import.CSVImportError, match="date column"):
        csv_import.detect_mapping(["Description", "Amount"])


def test_amount_parsing_handles_bank_formats():
    assert csv_import.parse_amount("$1,234.56") == 1234.56
    assert csv_import.parse_amount("(45.00)") == -45.00
    assert csv_import.parse_amount("-247.83") == -247.83
    assert csv_import.parse_amount("") is None
    assert csv_import.parse_amount("n/a") is None


def test_date_parsing_across_formats():
    assert csv_import.parse_date("04/12/2025") == "2025-04-12"
    assert csv_import.parse_date("2025-06-11") == "2025-06-11"
    assert csv_import.parse_date("Jun 03, 2025") == "2025-06-03"
    assert csv_import.parse_date("not a date") is None


def test_vendor_cleaning_strips_bank_noise():
    assert csv_import.clean_vendor("SQ *BOBS PLUMBING 04/18") == "BOBS PLUMBING"
    assert "4471" not in csv_import.clean_vendor("HOME DEPOT #4471 SEATTLE WA")
    assert "HOME DEPOT" in csv_import.clean_vendor("HOME DEPOT #4471 SEATTLE WA")


def test_same_charge_from_two_files_shares_a_dedupe_key():
    a = csv_import.dedupe_key("2025-04-12", 247.83, "HOME DEPOT #4471 SEATTLE WA")
    b = csv_import.dedupe_key("2025-04-12", 247.83, "HOME DEPOT #4471 SEATTLE WA")
    c = csv_import.dedupe_key("2025-04-12", 247.84, "HOME DEPOT #4471 SEATTLE WA")
    assert a == b
    assert a != c


def test_preview_separates_expenses_from_payments():
    preview = expenses.preview_csv(CHASE_CSV)
    assert preview["expense_rows"] == 3
    assert preview["income_or_transfer_rows"] == 1  # the card payment


# ---- import ------------------------------------------------------------

def test_import_skips_income_rows(env):
    conn, data_root, prop_id = env
    result = expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")
    assert result["imported"] == 3
    assert result["skipped"] == 1

    rows = expenses.list_transactions(conn, 2025)["transactions"]
    assert all(r["amount"] > 0 for r in rows)
    assert all(r["needs_review"] == 1 for r in rows)


def test_reimporting_the_same_file_adds_nothing(env):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")
    second = expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase_again.csv")
    assert second["imported"] == 0
    assert expenses.list_transactions(conn, 2025)["total"] == 3


def test_debit_credit_csv_imports(env):
    conn, data_root, prop_id = env
    result = expenses.import_csv(conn, data_root, 2025, prop_id, BANK_CSV, "bank.csv")
    assert result["imported"] == 2  # the rent deposit is income

    rows = expenses.list_transactions(conn, 2025)["transactions"]
    amounts = sorted(r["amount"] for r in rows)
    assert amounts == [185.00, 14500.00]


def test_unparseable_rows_are_reported_not_silently_dropped(env):
    conn, data_root, prop_id = env
    broken = "Date,Description,Amount\nnot-a-date,SOMETHING,-50.00\n2025-04-01,VALID ROW,-25.00\n"
    result = expenses.import_csv(conn, data_root, 2025, prop_id, broken, "broken.csv")
    assert result["imported"] == 1
    assert any("unrecognized date" in p for p in result["problems"])


def test_csv_is_archived_under_the_property(env):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")
    archived = data_root / "years" / "2025" / "03_Rental" / "Maple St" / "Expenses" / "imports" / "chase.csv"
    assert archived.exists()


# ---- categorization ----------------------------------------------------

def test_confidence_thresholds():
    assert transaction_classifier._apply_thresholds("repairs", 0.95) == ("repairs", 0.95, 0)
    assert transaction_classifier._apply_thresholds("repairs", 0.70) == ("repairs", 0.70, 1)
    cat, _, review = transaction_classifier._apply_thresholds("repairs", 0.30)
    assert cat == "unclear_needs_review" and review == 1


def test_depreciation_is_never_auto_assigned():
    cat, _, review = transaction_classifier._apply_thresholds("depreciation", 0.99)
    assert cat == "unclear_needs_review" and review == 1


def test_invalid_category_from_model_is_rejected():
    cat, _, _ = transaction_classifier._apply_thresholds("made_up_bucket", 0.99)
    assert cat == "unclear_needs_review"


def test_model_categorizes_pending(env, monkeypatch):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")
    stub_classifier(monkeypatch, {
        "HOME DEPOT": ("supplies", 0.9),
        "SEATTLE CITY LIGHT": ("utilities", 0.95),
        "BOBS PLUMBING": ("repairs", 0.6),
    })

    result = expenses.categorize_pending(conn, 2025)
    assert result["processed"] == 3
    assert result["by_source"]["llm"] == 3

    light = by_vendor(conn, "SEATTLE CITY LIGHT")
    assert light["category"] == "utilities"
    assert light["needs_review"] == 0            # high confidence clears review

    plumbing = by_vendor(conn, "BOBS PLUMBING")
    assert plumbing["category"] == "repairs"
    assert plumbing["needs_review"] == 1         # mid confidence stays flagged


def test_a_model_failure_leaves_review_items_not_an_exception(env, monkeypatch):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")

    import ollama_client
    monkeypatch.setattr(
        ollama_client, "generate",
        lambda *a, **k: (_ for _ in ()).throw(ollama_client.OllamaError("model down")),
    )
    result = expenses.categorize_pending(conn, 2025)
    assert result["processed"] == 3
    rows = expenses.list_transactions(conn, 2025)["transactions"]
    assert all(r["category"] == "unclear_needs_review" for r in rows)
    assert all(r["needs_review"] == 1 for r in rows)


# ---- rules -------------------------------------------------------------

def test_rules_beat_the_model(env, monkeypatch):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")
    rules_engine.create_rule(conn, "HOME DEPOT", "supplies", tax_year=2025)
    stub_classifier(monkeypatch, {"HOME DEPOT": ("capital_improvement", 0.99)})

    expenses.categorize_pending(conn, 2025)
    hd = by_vendor(conn, "HOME DEPOT")
    assert hd["category"] == "supplies"
    assert hd["suggestion_source"] == "rule"
    assert hd["needs_review"] == 0


def test_rule_matching_ignores_store_numbers(env):
    conn, _, _ = env
    rules_engine.create_rule(conn, "HOME DEPOT", "supplies", tax_year=2025)
    active = rules_engine.list_rules(conn, 2025)
    hit = rules_engine.apply_rules(active, "HOME DEPOT #9912 PORTLAND OR", "HOME DEPOT", None)
    assert hit["category"] == "supplies"


def test_invalid_rule_category_rejected(env):
    conn, _, _ = env
    with pytest.raises(ValueError, match="Unknown category"):
        rules_engine.create_rule(conn, "X", "not_a_category")


def test_invalid_regex_rejected(env):
    conn, _, _ = env
    with pytest.raises(ValueError, match="Invalid pattern"):
        rules_engine.create_rule(conn, "[unclosed", "repairs", match_type="regex")


def test_property_scoped_rule_does_not_leak(env):
    conn, _, prop_id = env
    rules_engine.create_rule(conn, "LAWN", "cleaning_maintenance", tax_year=2025, property_id=prop_id)
    active = rules_engine.list_rules(conn, 2025)
    assert rules_engine.apply_rules(active, "LAWN CARE", "LAWN CARE", prop_id) is not None
    assert rules_engine.apply_rules(active, "LAWN CARE", "LAWN CARE", 999) is None


def test_correcting_a_transaction_suggests_a_rule(env, monkeypatch):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")
    stub_classifier(monkeypatch, {"SEATTLE CITY LIGHT": ("repairs", 0.9)})
    expenses.categorize_pending(conn, 2025)

    txn = by_vendor(conn, "SEATTLE CITY LIGHT")
    result = expenses.verify(conn, txn["id"], "utilities")

    assert result["rule_suggestion"]["category"] == "utilities"
    assert "SEATTLE CITY LIGHT" in result["rule_suggestion"]["match_value"]
    # Suggested, not created — the user has to agree first.
    assert rules_engine.list_rules(conn, 2025) == []


def test_agreeing_with_the_model_suggests_nothing(env, monkeypatch):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")
    stub_classifier(monkeypatch, {"SEATTLE CITY LIGHT": ("utilities", 0.9)})
    expenses.categorize_pending(conn, 2025)

    txn = by_vendor(conn, "SEATTLE CITY LIGHT")
    assert expenses.verify(conn, txn["id"], "utilities")["rule_suggestion"] is None


# ---- verification and totals ------------------------------------------

def test_other_requires_a_sub_label(env, monkeypatch):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")
    txn_id = expenses.list_transactions(conn, 2025)["transactions"][0]["id"]
    with pytest.raises(ValueError, match="short label"):
        expenses.verify(conn, txn_id, "other")
    assert expenses.verify(conn, txn_id, "other", sub_label="Tenant screening")


def test_only_verified_transactions_reach_schedule_e(env, monkeypatch):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")
    stub_classifier(monkeypatch, {
        "HOME DEPOT": ("supplies", 0.99),
        "SEATTLE CITY LIGHT": ("utilities", 0.99),
        "BOBS PLUMBING": ("repairs", 0.99),
    })
    expenses.categorize_pending(conn, 2025)

    # High confidence cleared review, but nothing is verified yet.
    summary = expenses.schedule_e_summary(conn, 2025)
    assert summary["total_deductible"] == 0.0
    assert summary["unverified"]["count"] == 3
    assert summary["complete"] is False

    for txn in expenses.list_transactions(conn, 2025)["transactions"]:
        expenses.verify(conn, txn["id"], txn["category"])

    summary = expenses.schedule_e_summary(conn, 2025)
    assert summary["total_deductible"] == pytest.approx(247.83 + 142.50 + 680.00)
    assert summary["complete"] is True


def test_capital_improvements_stay_out_of_the_deduction(env, monkeypatch):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, BANK_CSV, "bank.csv")
    stub_classifier(monkeypatch, {
        "ROOF MASTERS": ("capital_improvement", 0.99),
        "ACME PROPERTY MGMT": ("management_fees", 0.99),
    })
    expenses.categorize_pending(conn, 2025)
    for txn in expenses.list_transactions(conn, 2025)["transactions"]:
        expenses.verify(conn, txn["id"], txn["category"])

    summary = expenses.schedule_e_summary(conn, 2025)
    assert summary["total_deductible"] == pytest.approx(185.00)
    assert summary["capital_improvements"]["total"] == pytest.approx(14500.00)

    improvements = expenses.capital_improvements(conn, 2025)
    assert len(improvements) == 1
    assert "ROOF MASTERS" in improvements[0]["vendor"]


def test_excluded_transactions_do_not_count(env):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")
    rows = expenses.list_transactions(conn, 2025)["transactions"]
    expenses.verify(conn, rows[0]["id"], "supplies", excluded=True)
    assert expenses.schedule_e_summary(conn, 2025)["total_deductible"] == 0.0


def test_schedule_e_lines_map_to_irs_line_numbers(env):
    conn, _, _ = env
    summary = expenses.schedule_e_summary(conn, 2025)
    lines = {line["code"]: line for line in summary["lines"]}
    assert lines["repairs"]["line"] == 14
    assert lines["utilities"]["line"] == 17
    assert lines["capital_improvement"]["line"] is None
    assert lines["capital_improvement"]["counts_toward_schedule_e"] is False


def test_bulk_verify(env):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")
    ids = [r["id"] for r in expenses.list_transactions(conn, 2025)["transactions"]]
    assert expenses.verify_bulk(conn, ids, "supplies") == 3
    assert expenses.schedule_e_summary(conn, 2025)["unverified"]["count"] == 0


def test_manual_transaction_with_category_is_verified_immediately(env):
    conn, _, prop_id = env
    txn_id = expenses.add_manual_transaction(
        conn, 2025, prop_id, "2025-07-04", 62.40, "Mileage — 120 miles at 0.52",
        category="auto_travel",
    )
    txn = expenses.get_transaction(conn, txn_id)
    assert txn["user_verified"] == 1
    assert txn["entry_method"] == "manual"
    assert expenses.schedule_e_summary(conn, 2025)["total_deductible"] == pytest.approx(62.40)


# ---- filtering ---------------------------------------------------------

def test_filters(env, monkeypatch):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")
    stub_classifier(monkeypatch, {"SEATTLE CITY LIGHT": ("utilities", 0.99)})
    expenses.categorize_pending(conn, 2025)

    assert expenses.list_transactions(conn, 2025, category="utilities")["total"] == 1
    assert expenses.list_transactions(conn, 2025, needs_review=True)["total"] == 2
    assert expenses.list_transactions(conn, 2025, search="PLUMBING")["total"] == 1
    assert expenses.list_transactions(conn, 2025, property_id=prop_id)["total"] == 3


# ---- receipts ----------------------------------------------------------

def test_receipt_field_parsing():
    text = "BOBS PLUMBING\n123 Main St\n04/18/2025\nLabor 500.00\nParts 180.00\nTOTAL: $680.00"
    assert receipts_module.parse_amount(text) == 680.00
    assert receipts_module.parse_date(text) == "2025-04-18"
    assert receipts_module.parse_vendor(text) == "BOBS PLUMBING"


def test_receipt_amount_falls_back_to_largest_figure():
    assert receipts_module.parse_amount("Item $12.00\nItem $45.50\n") == 45.50


def test_receipt_matches_transaction_on_amount_and_date(env, tmp_path):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")

    conn.execute(
        "INSERT INTO receipts(tax_year, property_id, file_path, file_hash, original_filename, "
        "vendor, receipt_date, amount) VALUES (?,?,?,?,?,?,?,?)",
        (2025, prop_id, "/tmp/r.pdf", "rh1", "r.pdf", "BOBS PLUMBING", "2025-04-18", 680.00),
    )
    conn.commit()
    receipt_id = conn.execute("SELECT id FROM receipts").fetchone()["id"]

    matches = receipts_module.suggest_matches(conn, receipt_id)
    assert len(matches) == 1
    assert matches[0]["amount"] == 680.00
    assert matches[0]["day_gap"] == 0


def test_receipt_outside_the_date_window_is_not_matched(env):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")
    conn.execute(
        "INSERT INTO receipts(tax_year, file_path, file_hash, original_filename, "
        "receipt_date, amount) VALUES (?,?,?,?,?,?)",
        (2025, "/tmp/r2.pdf", "rh2", "r2.pdf", "2025-09-01", 680.00),
    )
    conn.commit()
    receipt_id = conn.execute("SELECT id FROM receipts").fetchone()["id"]
    assert receipts_module.suggest_matches(conn, receipt_id) == []


def test_linking_a_receipt_updates_both_sides(env):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")
    txn_id = expenses.list_transactions(conn, 2025)["transactions"][0]["id"]
    conn.execute(
        "INSERT INTO receipts(tax_year, file_path, file_hash, original_filename, amount) "
        "VALUES (?,?,?,?,?)",
        (2025, "/tmp/r3.pdf", "rh3", "r3.pdf", 247.83),
    )
    conn.commit()
    receipt_id = conn.execute("SELECT id FROM receipts").fetchone()["id"]

    receipts_module.link(conn, receipt_id, txn_id)
    assert expenses.get_transaction(conn, txn_id)["receipt_path"] == "/tmp/r3.pdf"
    assert len(expenses.get_transaction(conn, txn_id)["receipts"]) == 1


# ---- similarity assist -------------------------------------------------

def test_similarity_suggestion_still_requires_review(env, monkeypatch):
    """A neighbour match is a suggestion, never a verdict."""
    conn, data_root, prop_id = env
    if not connection.vec_available():
        pytest.skip("sqlite-vec not loadable here")

    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")

    service = EmbeddingService(conn)
    monkeypatch.setattr(EmbeddingService, "enabled", lambda self: True)
    monkeypatch.setattr(
        EmbeddingService, "suggest_category",
        lambda self, description, amount, k=5: (
            {"category": "supplies", "confidence": 0.95,
             "suggestion_source": "similarity", "neighbors": []}
            if "HOME DEPOT" in description.upper() else None
        ),
    )
    stub_classifier(monkeypatch, {})

    result = expenses.categorize_pending(conn, 2025)
    assert result["by_source"]["similarity"] == 1

    hd = by_vendor(conn, "HOME DEPOT")
    assert hd["category"] == "supplies"
    assert hd["suggestion_source"] == "similarity"
    assert hd["needs_review"] == 1
    assert hd["user_verified"] == 0


def test_categorization_works_with_embeddings_off(env, monkeypatch):
    conn, data_root, prop_id = env
    expenses.import_csv(conn, data_root, 2025, prop_id, CHASE_CSV, "chase.csv")
    monkeypatch.setattr(EmbeddingService, "enabled", lambda self: False)
    stub_classifier(monkeypatch, {"HOME DEPOT": ("supplies", 0.9)})

    result = expenses.categorize_pending(conn, 2025)
    assert result["processed"] == 3
    assert result["by_source"]["similarity"] == 0
