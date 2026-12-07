"""Package generation — the last step before TurboTax.

Produces a timestamped folder holding everything needed to transcribe or import
the return: human-readable PDFs, machine-readable CSVs, and a zip of every source
document so an accountant or a future audit has the originals in one place.

Generating while blockers are open is allowed but never silent. The packet says
so on its first page, and the manifest records that it was exported anyway.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import shutil
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path

import expenses
from crypto import form8949
from issues import engine as issues_engine
from models import schedule_e
from output import collect, render
from security import auth, vault

log = logging.getLogger(__name__)


class NotReadyError(RuntimeError):
    """Raised when blockers are open and the caller did not opt in."""


def generate(
    conn: sqlite3.Connection,
    data_root: Path,
    tax_year: int,
    export_anyway: bool = False,
) -> dict:
    readiness = issues_engine.readiness(conn, tax_year)
    if readiness["blockers"] and not export_anyway:
        raise NotReadyError(
            f"{readiness['blockers']} blocker(s) are still open. Resolve them, set them aside, "
            "or export anyway if you have decided they are fine."
        )

    data = collect.collect(conn, tax_year)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    generated = data_root / "years" / str(tax_year) / "99_Generated"
    out_dir = generated / f"package_{stamp}"
    # Two runs inside the same second must not land in the same folder — an
    # earlier package is a record of what you exported and is never overwritten.
    counter = 2
    while out_dir.exists():
        out_dir = generated / f"package_{stamp}_{counter}"
        counter += 1
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest: list[dict] = []

    def record(path: Path, kind: str, description: str, count: int | None = None):
        manifest.append({
            "name": path.name,
            "path": str(path),
            "kind": kind,
            "description": description,
            "count": count,
            "bytes": path.stat().st_size if path.exists() else 0,
        })

    # ---- human-readable -------------------------------------------------

    summary = render.summary_pdf(out_dir / f"Tax_Prep_Summary_{tax_year}.pdf", data)
    record(summary, "pdf", "Every confirmed figure, in TurboTax interview order")

    checklist = render.checklist_pdf(out_dir / f"Transcription_Checklist_{tax_year}.pdf", data)
    record(
        checklist, "pdf", "One tickable line per figure to enter",
        len(collect.transcription_lines(data)),
    )

    for entry in data["rental"]["properties"]:
        label = _slug(entry["property"]["label"])
        path = render.schedule_e_pdf(
            out_dir / f"Rental_Schedule_E_{label}_{tax_year}.pdf", tax_year, entry
        )
        record(path, "pdf", f"Schedule E detail for {entry['property']['label']}")

    if any(p["improvements"] for p in data["rental"]["properties"]):
        improvements = render.improvements_pdf(
            out_dir / f"Capital_Improvements_{tax_year}.pdf", data
        )
        record(improvements, "pdf", "Improvements to carry into your depreciation schedule")

    # ---- machine-readable ----------------------------------------------

    for term, name in (("short", "short_term"), ("long", "long_term")):
        rows = form8949.rows_for_term(conn, tax_year, term)
        path = out_dir / f"form_8949_{name}_{tax_year}.csv"
        path.write_text(_csv(rows, form8949.COLUMNS), encoding="utf-8")
        record(path, "csv", f"Form 8949 {term}-term, importable into TurboTax", len(rows))

    income = form8949.income_rows(conn, tax_year)
    income_path = out_dir / f"schedule_1_crypto_income_{tax_year}.csv"
    income_path.write_text(_csv(income, form8949.INCOME_COLUMNS), encoding="utf-8")
    record(income_path, "csv", "Crypto ordinary income for Schedule 1", len(income))

    for entry in data["rental"]["properties"]:
        label = _slug(entry["property"]["label"])
        rows = _schedule_e_rows(entry)
        path = out_dir / f"schedule_e_{label}_{tax_year}.csv"
        path.write_text(_csv(rows, SCHEDULE_E_COLUMNS), encoding="utf-8")
        record(
            path, "csv",
            f"Every confirmed {entry['property']['label']} transaction, for review",
            len(rows),
        )

    # ---- source bundle ---------------------------------------------------

    bundle = _bundle(conn, data_root, tax_year, out_dir, data)
    if bundle:
        record(bundle["path"], "zip", "Every source document, originals", bundle["count"])

    # ---- manifest --------------------------------------------------------

    manifest_path = out_dir / "MANIFEST.json"
    payload = {
        "tax_year": tax_year,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "readiness": readiness,
        "exported_with_open_blockers": bool(readiness["blockers"]),
        "files": manifest,
    }
    manifest_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    readme = out_dir / "README.txt"
    readme.write_text(_readme(tax_year, readiness, manifest), encoding="utf-8")

    conn.execute(
        "INSERT INTO output_packages(tax_year, directory, readiness_pct, open_blockers, "
        "exported_anyway, file_manifest) VALUES (?,?,?,?,?,?)",
        (
            tax_year, str(out_dir), readiness["documents"]["pct"], readiness["blockers"],
            int(bool(readiness["blockers"])), json.dumps(manifest),
        ),
    )
    conn.commit()

    return {
        "directory": str(out_dir),
        "files": manifest,
        "readiness": readiness,
        "exported_with_open_blockers": bool(readiness["blockers"]),
    }


SCHEDULE_E_COLUMNS = [
    "Date", "Vendor", "Description", "Schedule E Line", "Category", "Amount",
    "Sub-label", "Receipt", "Notes",
]


def _schedule_e_rows(entry: dict) -> list[dict]:
    rows = []
    for txn in sorted(entry["transactions"], key=lambda t: t["transaction_date"]):
        if not txn["user_verified"] or txn["excluded"]:
            continue
        category = txn["category"] or ""
        definition = schedule_e.BY_CODE.get(category)
        rows.append({
            "Date": txn["transaction_date"],
            "Vendor": txn["vendor"] or "",
            "Description": txn["description"] or "",
            "Schedule E Line": definition.line if definition and definition.line else "",
            "Category": schedule_e.label(category),
            "Amount": f"{txn['amount']:.2f}",
            "Sub-label": txn["sub_label"] or "",
            "Receipt": "yes" if txn["receipt_path"] else "",
            "Notes": txn["notes"] or "",
        })
    return rows


def _bundle(conn, data_root: Path, tax_year: int, out_dir: Path, data: dict) -> dict | None:
    """Zip every source document and receipt, organized by category."""
    documents = [
        (Path(doc["file_path"]), f"documents/{doc['doc_type']}/{Path(doc['file_path']).name}")
        for doc in data["documents"]
    ]

    receipts = [
        (Path(r["file_path"]), f"receipts/{Path(r['file_path']).name}")
        for r in conn.execute(
            "SELECT file_path FROM receipts WHERE tax_year = ?", (tax_year,)
        )
    ]

    imports_dir = data_root / "years" / str(tax_year) / "03_Rental"
    csv_sources = [
        (path, f"imports/{path.parent.parent.parent.name}/{path.name}")
        for path in imports_dir.rglob("Expenses/imports/*.csv")
    ]
    crypto_dir = data_root / "years" / str(tax_year) / "05_Other" / "Crypto"
    csv_sources += [
        (path, f"imports/crypto/{path.parent.name}/{path.name}")
        for path in crypto_dir.rglob("*.csv")
    ]

    entries = documents + receipts + csv_sources
    present = [(src, arc) for src, arc in entries if src.exists()]
    if not present:
        return None

    path = out_dir / f"source_documents_{tax_year}.zip"
    vkey = auth.get_vault_key()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for src, arcname in present:
            if vault.is_encrypted_file(src):
                archive.writestr(arcname, vault.read_file_bytes(src, vkey))
            else:
                archive.write(src, arcname)
        missing = [str(src) for src, _ in entries if not src.exists()]
        if missing:
            archive.writestr(
                "MISSING_FILES.txt",
                "These records point at files that are no longer on disk:\n\n"
                + "\n".join(missing),
            )
    return {"path": path, "count": len(present)}


def _csv(rows: list[dict], columns: list[str]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def _slug(text: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in text).strip("_") or "property"


def _readme(tax_year: int, readiness: dict, manifest: list[dict]) -> str:
    lines = [
        f"Tax Document Hub — {tax_year} return package",
        "=" * 52,
        "",
        f"Generated {datetime.now().strftime('%B %d, %Y at %I:%M %p')}.",
        f"Documents confirmed: {readiness['documents']['verified']} of "
        f"{readiness['documents']['expected']}.",
        "",
    ]

    if readiness["blockers"]:
        lines += [
            f"WARNING: {readiness['blockers']} blocker(s) were still open when this was",
            "generated. See the outstanding items at the end of the summary PDF.",
            "",
        ]

    lines += ["Where to start", "-" * 52, ""]
    lines += [
        "1. Open the Transcription Checklist and work down it while TurboTax is open.",
        "2. Import the form_8949 CSVs rather than typing crypto trades by hand.",
        "3. Keep the source zip. It is the originals behind every figure here.",
        "",
        "Contents",
        "-" * 52,
        "",
    ]

    for entry in manifest:
        count = f"  ({entry['count']} rows)" if entry.get("count") is not None else ""
        lines.append(f"{entry['name']}{count}")
        lines.append(f"    {entry['description']}")
        lines.append("")

    lines += [
        "Notes",
        "-" * 52,
        "",
        "This is not a filed return. It is preparation material for entering your",
        "return in TurboTax or handing to a preparer. Every figure was confirmed by",
        "you against its source document — nothing here was estimated.",
        "",
        "Capital improvements are listed separately because they are depreciated",
        "over time rather than deducted this year. This app does not compute",
        "depreciation.",
        "",
    ]
    return "\n".join(lines)


# ---- history -----------------------------------------------------------

def list_packages(conn: sqlite3.Connection, tax_year: int | None = None) -> list[dict]:
    sql = "SELECT * FROM output_packages"
    params: tuple = ()
    if tax_year is not None:
        sql += " WHERE tax_year = ?"
        params = (tax_year,)
    sql += " ORDER BY generated_at DESC"

    out = []
    for row in conn.execute(sql, params):
        entry = dict(row)
        try:
            entry["file_manifest"] = json.loads(entry["file_manifest"])
        except ValueError:
            entry["file_manifest"] = []
        entry["exists"] = Path(entry["directory"]).exists()
        out.append(entry)
    return out


def preview(conn: sqlite3.Connection, tax_year: int) -> dict:
    """What a package would contain, without writing anything."""
    data = collect.collect(conn, tax_year)
    lines = collect.transcription_lines(data)

    files = [
        f"Tax_Prep_Summary_{tax_year}.pdf",
        f"Transcription_Checklist_{tax_year}.pdf",
    ]
    for entry in data["rental"]["properties"]:
        files.append(f"Rental_Schedule_E_{_slug(entry['property']['label'])}_{tax_year}.pdf")
    if any(p["improvements"] for p in data["rental"]["properties"]):
        files.append(f"Capital_Improvements_{tax_year}.pdf")
    files += [
        f"form_8949_short_term_{tax_year}.csv",
        f"form_8949_long_term_{tax_year}.csv",
        f"schedule_1_crypto_income_{tax_year}.csv",
    ]
    for entry in data["rental"]["properties"]:
        files.append(f"schedule_e_{_slug(entry['property']['label'])}_{tax_year}.csv")
    files += [f"source_documents_{tax_year}.zip", "MANIFEST.json", "README.txt"]

    return {
        "tax_year": tax_year,
        "readiness": data["readiness"],
        "transcription_lines": len(lines),
        "sections": {
            key: len(blocks) for key, blocks in data["sections"].items() if blocks
        },
        "would_write": files,
        "blocked": data["readiness"]["blockers"] > 0,
    }
