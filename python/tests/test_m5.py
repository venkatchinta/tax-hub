"""Milestone 5 acceptance tests.

Generated PDFs are read back with pdfplumber and asserted on their actual text,
so a rendering regression fails here rather than in front of the user at the
worst possible moment.
"""
from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import checklist as checklist_builder
import expenses
from crypto import ledger
from crypto.basis import rebuild
from db import connection, repository as repo
from issues import engine as issues_engine
from models.profile import Employer, PrimaryHome, RentalProperty, TaxProfile
from output import collect, package

pdfplumber = pytest.importorskip("pdfplumber")

PROFILE = TaxProfile(
    employers=[Employer(name="Acme Corp")],
    primary_home=PrimaryHome(mortgage_servicer="Chase"),
    rentals=[RentalProperty(label="Maple St", mortgage_servicer="Wells Fargo")],
)

COINBASE_CSV = """Timestamp,Transaction Type,Asset,Quantity Transacted,Subtotal,Total (inclusive of fees and/or spread),Fees and/or Spread,Notes
2024-03-15T14:22:11Z,Buy,BTC,0.5,20000.00,20100.00,100.00,Bought 0.5 BTC
2025-08-20T16:45:00Z,Sell,BTC,0.5,45000.00,44900.00,100.00,Sold 0.5 BTC
2025-05-01T12:00:00Z,Staking Income,ETH,1.2,3600.00,3600.00,0.00,Staking reward
"""


def read_pdf(path: Path) -> str:
    """Page text with whitespace normalized, so line wrapping does not break
    an assertion about what the document actually says."""
    with pdfplumber.open(path) as pdf:
        raw = "\n".join(page.extract_text() or "" for page in pdf.pages)
    return " ".join(raw.split())


def read_pdf_lines(path: Path) -> str:
    with pdfplumber.open(path) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def add_document(conn, year, doc_type, source, fields, data_root=None):
    file_path = f"/tmp/nonexistent_{doc_type}_{source}.pdf"
    if data_root:
        real = Path(data_root) / "years" / str(year) / "01_Income"
        real.mkdir(parents=True, exist_ok=True)
        target = real / f"{doc_type}_{source}.pdf".replace(" ", "_")
        target.write_bytes(b"%PDF-1.4\n%%EOF\n")
        file_path = str(target)

    doc_id = repo.insert_document(
        conn, tax_year=year, file_path=file_path,
        file_hash=f"h{year}{doc_type}{source}", original_filename=f"{doc_type}.pdf",
        doc_type=doc_type, source=source, status="verified",
        extracted_json=json.dumps(fields), verified_at=f"{year + 1}-01-15T00:00:00",
    )
    repo.match_checklist_item(conn, year, doc_id, doc_type, source)
    repo.set_checklist_status_for_document(conn, doc_id, "verified")
    return doc_id


def complete_year(conn, data_root):
    """Everything the profile expects, all verified — a clean year."""
    for doc_type, source, fields in [
        ("W-2", "Acme Corp", {
            "wages_box1": 184320.00, "federal_tax_withheld_box2": 38907.44,
            "social_security_wages_box3": 168600.00, "social_security_tax_box4": 10453.20,
        }),
        ("1098", "Chase", {"mortgage_interest_box1": 9214.55,
                           "outstanding_principal_box2": 310000.00}),
        ("property_tax_statement", "King County", {"total_tax_paid": 6842.00}),
        ("1098", "Wells Fargo", {"mortgage_interest_box1": 14208.31,
                                 "outstanding_principal_box2": 382500.00}),
        ("property_tax_statement", "Maple St", {"total_tax_paid": 3421.00}),
        ("insurance_statement", "Maple St", {"total_premium_paid": 1240.00}),
    ]:
        add_document(conn, 2025, doc_type, source, fields, data_root)


@pytest.fixture()
def env(tmp_path):
    conn = connection.connect(tmp_path / "app.db")
    connection.migrate(conn)
    repo.upsert_tax_year(conn, 2024, PROFILE)
    repo.upsert_tax_year(conn, 2025, PROFILE)
    repo.replace_checklist(conn, 2025, checklist_builder.build(PROFILE))
    props = expenses.ensure_properties(conn, 2025, ["Maple St"])
    yield conn, tmp_path / "data", props[0]["id"]
    conn.close()


# ---- migration ---------------------------------------------------------

def test_m5_tables_exist_and_migration_is_idempotent(env):
    conn, _, _ = env
    version = connection.current_version(conn)
    assert version >= 5
    assert connection.migrate(conn) == version

    names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "output_packages" in names


def test_m4_data_survives_the_m5_migration(tmp_path):
    conn = connection.connect(tmp_path / "old.db")
    from db.connection import MIGRATIONS_DIR

    for name in ("001_initial.sql", "002_rental_expenses.sql", "003_crypto.sql",
                 "004_issues.sql"):
        conn.executescript((MIGRATIONS_DIR / name).read_text())
    conn.commit()
    repo.upsert_tax_year(conn, 2025, TaxProfile())
    conn.execute(
        "INSERT INTO issues(tax_year, fingerprint, code, severity, category, title) "
        "VALUES (2025, 'fp1', 'test', 'warning', 'documents', 'Keep me')"
    )
    conn.commit()
    assert connection.current_version(conn) == 4

    assert connection.migrate(conn) >= 5
    assert conn.execute("SELECT COUNT(*) c FROM issues").fetchone()["c"] == 1
    conn.close()


# ---- the gate ----------------------------------------------------------

def test_generation_is_blocked_while_blockers_are_open(env):
    conn, data_root, _ = env
    issues_engine.evaluate(conn, 2025)

    with pytest.raises(package.NotReadyError, match="blocker"):
        package.generate(conn, data_root, 2025)


def test_export_anyway_works_but_is_recorded(env):
    conn, data_root, _ = env
    issues_engine.evaluate(conn, 2025)

    result = package.generate(conn, data_root, 2025, export_anyway=True)
    assert result["exported_with_open_blockers"] is True

    row = conn.execute("SELECT * FROM output_packages ORDER BY id DESC LIMIT 1").fetchone()
    assert row["exported_anyway"] == 1
    assert row["open_blockers"] > 0


def test_export_anyway_says_so_on_the_first_page(env):
    conn, data_root, _ = env
    issues_engine.evaluate(conn, 2025)
    result = package.generate(conn, data_root, 2025, export_anyway=True)

    summary = next(f for f in result["files"] if f["name"].startswith("Tax_Prep_Summary"))
    text = read_pdf(Path(summary["path"]))
    assert "before every check cleared" in text
    assert "Outstanding items" in text


def test_clean_year_generates_without_the_override(env):
    conn, data_root, _ = env
    complete_year(conn, data_root)
    issues_engine.evaluate(conn, 2025)

    readiness = issues_engine.readiness(conn, 2025)
    assert readiness["blockers"] == 0, [
        i["title"] for i in issues_engine.list_issues(conn, 2025, severity="blocker")
    ]

    result = package.generate(conn, data_root, 2025)
    assert result["exported_with_open_blockers"] is False


# ---- what gets written -------------------------------------------------

@pytest.fixture()
def built(env):
    conn, data_root, prop_id = env
    complete_year(conn, data_root)

    for date, amount, description, category in [
        ("2025-04-15", 142.50, "SEATTLE CITY LIGHT", "utilities"),
        ("2025-04-18", 680.00, "BOBS PLUMBING", "repairs"),
        ("2025-05-02", 1240.00, "STATE FARM LANDLORD POLICY", "insurance"),
        ("2025-07-01", 3421.00, "KING COUNTY PROPERTY TAX", "taxes"),
        ("2025-06-03", 14500.00, "ROOF MASTERS LLC", "capital_improvement"),
    ]:
        expenses.add_manual_transaction(
            conn, 2025, prop_id, date, amount, description, category=category
        )

    ledger.ensure_accounts(conn, 2025, ["Coinbase"])
    account_id = ledger.list_accounts(conn, 2025)[0]["id"]
    ledger.import_csv(conn, data_root, 2025, account_id, COINBASE_CSV, "coinbase.csv")
    rebuild(conn, 2024)
    rebuild(conn, 2025)
    ledger.verify_bulk(
        conn, [t["id"] for t in ledger.list_transactions(conn, 2025)["transactions"]]
    )

    issues_engine.evaluate(conn, 2025)
    result = package.generate(conn, data_root, 2025, export_anyway=True)
    return conn, data_root, result, {f["name"]: Path(f["path"]) for f in result["files"]}


def test_every_expected_file_is_written(built):
    _, _, result, files = built
    for expected in [
        "Tax_Prep_Summary_2025.pdf",
        "Transcription_Checklist_2025.pdf",
        "Rental_Schedule_E_Maple_St_2025.pdf",
        "Capital_Improvements_2025.pdf",
        "form_8949_short_term_2025.csv",
        "form_8949_long_term_2025.csv",
        "schedule_1_crypto_income_2025.csv",
        "schedule_e_Maple_St_2025.csv",
        "source_documents_2025.zip",
    ]:
        assert expected in files, f"{expected} missing from {sorted(files)}"
        assert files[expected].exists()
        assert files[expected].stat().st_size > 0


def test_manifest_and_readme_land_in_the_folder(built):
    _, _, result, _ = built
    directory = Path(result["directory"])
    assert (directory / "MANIFEST.json").exists()
    assert (directory / "README.txt").exists()

    manifest = json.loads((directory / "MANIFEST.json").read_text())
    assert manifest["tax_year"] == 2025
    assert len(manifest["files"]) == len(result["files"])


def test_summary_pdf_carries_the_real_figures(built):
    _, _, _, files = built
    text = read_pdf(files["Tax_Prep_Summary_2025.pdf"])

    assert "Wages (W-2)" in text
    assert "184,320.00" in text
    assert "Homeownership deductions" in text
    assert "14,208.31" in text          # the rental 1098
    assert "Rental property" in text
    assert "Health savings" not in text  # no HSA in this profile — section omitted


def test_summary_pdf_follows_the_interview_order(built):
    _, _, _, files = built
    text = read_pdf(files["Tax_Prep_Summary_2025.pdf"])

    order = [
        "Personal information", "Wages (W-2)", "Investment sales",
        "Rental property", "Homeownership deductions",
    ]
    positions = [text.find(heading) for heading in order]
    assert all(p >= 0 for p in positions), dict(zip(order, positions))
    assert positions == sorted(positions)


def test_capital_improvements_are_shown_but_kept_out_of_the_deduction(built):
    _, _, _, files = built
    schedule_e_text = read_pdf(files["Rental_Schedule_E_Maple_St_2025.pdf"])

    # 142.50 + 680 + 1240 + 3421 = 5483.50; the 14500 roof is excluded.
    assert "5,483.50" in schedule_e_text
    assert "14,500.00" in schedule_e_text
    assert "excluded from the totals above" in schedule_e_text
    assert "depreciated" in schedule_e_text


def test_improvements_pdf_explains_the_distinction(built):
    _, _, _, files = built
    text = read_pdf(files["Capital_Improvements_2025.pdf"])
    assert "ROOF MASTERS" in text
    assert "repair restores original condition" in text
    assert "does not compute depreciation" in text


def test_checklist_has_a_line_per_figure(built):
    _, _, result, files = built
    text = read_pdf(files["Transcription_Checklist_2025.pdf"])

    assert "Wages & Income" in text
    assert "Deductions & Credits" in text
    assert "Box 1 — Wages" in text

    entry = next(f for f in result["files"] if f["name"].startswith("Transcription"))
    assert entry["count"] > 10


def test_schedule_e_csv_carries_irs_line_numbers(built):
    _, _, _, files = built
    lines = files["schedule_e_Maple_St_2025.csv"].read_text().strip().splitlines()
    assert lines[0].startswith("Date,Vendor,Description,Schedule E Line")

    rows = [line.split(",") for line in lines[1:]]
    repairs = next(r for r in rows if "PLUMBING" in r[1])
    assert repairs[3] == "14"       # Schedule E line for repairs
    assert repairs[5] == "680.00"

    roof = next(r for r in rows if "ROOF" in r[1])
    assert roof[3] == ""            # capital improvements have no Schedule E line


def test_form_8949_csvs_are_importable(built):
    _, _, _, files = built
    long_term = files["form_8949_long_term_2025.csv"].read_text()
    assert long_term.startswith("Description,Date Acquired,Date Sold,Proceeds,Cost Basis,Gain/Loss")
    assert "0.5 BTC" in long_term
    assert "20100.00" in long_term

    income = files["schedule_1_crypto_income_2025.csv"].read_text()
    assert "staking" in income
    assert "3600.00" in income


def test_source_bundle_contains_the_originals(built):
    _, _, _, files = built
    with zipfile.ZipFile(files["source_documents_2025.zip"]) as archive:
        names = archive.namelist()

    assert any(n.startswith("documents/W-2/") for n in names)
    assert any(n.startswith("documents/1098/") for n in names)
    assert any("coinbase.csv" in n for n in names)


def test_bundle_records_files_that_vanished_from_disk(env):
    """A document row whose file was deleted must be named, not silently dropped."""
    conn, data_root, _ = env
    complete_year(conn, data_root)
    repo.insert_document(
        conn, tax_year=2025, file_path="/tmp/gone_forever.pdf", file_hash="gone",
        original_filename="gone.pdf", doc_type="1099-INT", source="Old Bank",
        status="verified", extracted_json=json.dumps({"interest_income_box1": 12.0}),
    )
    issues_engine.evaluate(conn, 2025)
    result = package.generate(conn, data_root, 2025, export_anyway=True)

    bundle = next(f for f in result["files"] if f["name"].endswith(".zip"))
    with zipfile.ZipFile(bundle["path"]) as archive:
        assert "MISSING_FILES.txt" in archive.namelist()
        assert "gone_forever.pdf" in archive.read("MISSING_FILES.txt").decode()


# ---- collection --------------------------------------------------------

def test_only_verified_documents_reach_the_packet(env, tmp_path):
    conn, data_root, _ = env
    complete_year(conn, data_root)
    repo.insert_document(
        conn, tax_year=2025, file_path="/tmp/unverified.pdf", file_hash="unver",
        original_filename="unverified.pdf", doc_type="1099-INT", source="Some Bank",
        status="extracted", extracted_json=json.dumps({"interest_income_box1": 99999.0}),
    )

    data = collect.collect(conn, 2025)
    rendered = json.dumps(data["sections"])
    assert "99999" not in rendered
    assert "99,999" not in rendered


def test_transcription_lines_name_the_turbotax_screen(env, data_root=None):
    conn, data_root, _ = env
    complete_year(conn, data_root)
    lines = collect.transcription_lines(collect.collect(conn, 2025))

    wages = next(line for line in lines if "Wages" in line["field"])
    assert wages["screen"] == "Wages & Income → Job (W-2)"
    assert wages["value"] == "$184,320.00"

    assert not any(line["screen"] == "Personal information" for line in lines)


def test_empty_year_still_produces_a_valid_packet(env):
    """No documents at all must not crash the renderer."""
    conn, data_root, _ = env
    issues_engine.evaluate(conn, 2025)
    result = package.generate(conn, data_root, 2025, export_anyway=True)

    summary = next(f for f in result["files"] if f["name"].startswith("Tax_Prep_Summary"))
    text = read_pdf(Path(summary["path"]))
    assert "Tax Prep Summary" in text

    checklist = next(f for f in result["files"] if f["name"].startswith("Transcription"))
    assert "no figures have been confirmed" in read_pdf(Path(checklist["path"]))


# ---- history and preview ----------------------------------------------

def test_preview_writes_nothing(env):
    conn, data_root, _ = env
    complete_year(conn, data_root)
    issues_engine.evaluate(conn, 2025)

    result = package.preview(conn, 2025)
    assert result["transcription_lines"] > 0
    assert any(f.startswith("Tax_Prep_Summary") for f in result["would_write"])

    generated = data_root / "years" / "2025" / "99_Generated"
    assert not generated.exists() or not list(generated.glob("package_*"))


def test_each_generation_is_its_own_folder(env):
    conn, data_root, _ = env
    complete_year(conn, data_root)
    issues_engine.evaluate(conn, 2025)

    first = package.generate(conn, data_root, 2025, export_anyway=True)
    second = package.generate(conn, data_root, 2025, export_anyway=True)

    assert first["directory"] != second["directory"]
    assert Path(first["directory"]).exists()   # the earlier one is never overwritten
    assert len(package.list_packages(conn, 2025)) == 2


def test_package_history_records_readiness_at_the_time(built):
    conn, _, _, _ = built
    history = package.list_packages(conn, 2025)
    assert history[0]["exists"] is True
    assert isinstance(history[0]["file_manifest"], list)
    assert history[0]["file_manifest"]
