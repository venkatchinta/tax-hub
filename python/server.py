"""Tax Document Hub — local FastAPI sidecar.

Binds to 127.0.0.1 only. Nothing here reaches the network beyond localhost.
"""
from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import os
import shutil
import sys
import tempfile
import uuid
from datetime import date, datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, UploadFile, File, Form, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).parent))

import carryforwards as cf  # noqa: E402
import checklist as checklist_builder  # noqa: E402
import expenses  # noqa: E402
import forecast as forecast_engine  # noqa: E402
from tax_rules import list_countries  # noqa: E402
from crypto import form8949, ledger  # noqa: E402
from issues import engine as issues_engine, snapshot as snapshots  # noqa: E402
from output import package as output_package  # noqa: E402
from output.package import NotReadyError  # noqa: E402
from crypto.parsers import CryptoParseError  # noqa: E402
import llm  # noqa: E402
import mcp_hub  # noqa: E402
import ollama_client as ollama  # noqa: E402
import pipeline  # noqa: E402
import receipts as receipts_module  # noqa: E402
import rules as rules_engine  # noqa: E402
from csv_import import CSVImportError  # noqa: E402
from db import connection, repository as repo  # noqa: E402
from embeddings.service import EmbeddingService  # noqa: E402
from extractors.pdf_text import EncryptedPDFError  # noqa: E402
from extractors.validators import current_tax_year_default, selectable_tax_years  # noqa: E402
from models import documents as document_models, schedule_e  # noqa: E402
from models.profile import TaxProfile  # noqa: E402
from security import auth, vault  # noqa: E402

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s"
)
log = logging.getLogger("taxhub")

app = FastAPI(title="Tax Document Hub Sidecar", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "file://"],
    allow_methods=["*"],
    allow_headers=["*"],
)

DATA_ROOT: Path = Path.home() / "Documents" / "TaxHub"
conn = None
REINDEX_JOBS: dict[str, dict] = {}


def startup(data_root: Path) -> None:
    global DATA_ROOT, conn
    DATA_ROOT = data_root
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    conn = connection.connect(DATA_ROOT / "app.db")
    connection.migrate(conn)

    auth.STATE.reset_for_connection(conn)
    cfg = llm.load_config_from_db(conn)

    # Guard against mixing vector spaces if the embed model ever changes.
    stored = connection.get_setting(conn, "embed_model")
    if stored and cfg.embed_model and stored != cfg.embed_model:
        log.warning("embedding model changed %s -> %s; rebuilding vectors", stored, cfg.embed_model)
        connection.reset_vector_space(conn)
    if cfg.embed_model:
        connection.set_setting(conn, "embed_model", cfg.embed_model)


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    if request.method == "OPTIONS":
        return await call_next(request)

    path = request.url.path
    # /health stays open for Electron's boot wait loop.
    if path != "/health":
        auth_header = request.headers.get("authorization") or ""
        presented = ""
        if auth_header.lower().startswith("bearer "):
            presented = auth_header[7:].strip()
        elif request.method == "GET":
            # Allow ?token= for <iframe> PDF viewing and direct file downloads.
            presented = request.query_params.get("token", "")

        if not auth.STATE.verify_session_token(presented):
            return JSONResponse(
                status_code=401,
                content={"detail": "Invalid or missing session token."},
            )

        if conn is not None and not path.startswith("/auth/"):
            if auth.STATE.check_idle_lock(conn):
                return JSONResponse(
                    status_code=423,
                    content={"detail": "Tax Document Hub is locked. Unlock to continue."},
                )
            auth.STATE.touch()

    return await call_next(request)


def _serve_vault_file(path: Path, filename: str):
    """Serve a stored PDF/receipt, decrypting on the fly if encrypted at rest."""
    if not path.exists():
        raise HTTPException(404, f"File missing on disk: {path}")
    if vault.is_encrypted_file(path):
        try:
            plain = vault.read_file_bytes(path, auth.get_vault_key())
        except vault.VaultLockedError as exc:
            raise HTTPException(423, str(exc)) from exc
        except vault.VaultDecryptError as exc:
            raise HTTPException(500, str(exc)) from exc
        media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        return Response(
            content=plain,
            media_type=media_type,
            headers={"Content-Disposition": f'inline; filename="{filename}"'},
        )
    return FileResponse(path, filename=filename)


# ---- health ------------------------------------------------------------

@app.get("/health")
def health() -> dict:
    auth_status = auth.status(conn)
    status = llm.health()
    embeddings = EmbeddingService(conn)
    embed_model = status["resolved_models"].get("embed") or ""
    if auth_status["locked"]:
        app_status = "locked"
    elif status["reachable"] and not status["models_missing"]:
        app_status = "ok"
    else:
        app_status = "setup_required"
    return {
        "status": app_status,
        "auth": auth_status,
        "llm": status,
        "ollama": {
            "reachable": status["reachable"],
            "models_available": status["models_available"],
            "models_missing": status["models_missing"],
        },
        "embeddings": {
            "enabled": embeddings.enabled(),
            "model": embed_model or None,
            "dim": connection.get_embed_dim(conn),
            "vec_extension": connection.vec_available(),
        },
        "db_schema_version": conn.execute(
            "SELECT MAX(version) AS v FROM schema_version"
        ).fetchone()["v"],
        "data_root": None if auth_status["locked"] else str(DATA_ROOT),
    }


# ---- years and profile -------------------------------------------------

class ProfileBody(BaseModel):
    profile: TaxProfile


@app.get("/years")
def get_years() -> dict:
    configured = repo.list_years(conn)
    available = selectable_tax_years(configured)
    return {
        "years": available,
        "configured_years": configured,
        "current_year": date.today().year,
        "default_year": configured[0] if configured else current_tax_year_default(),
    }


@app.get("/years/{year}/profile")
def get_profile(year: int) -> dict:
    profile = repo.get_profile(conn, year)
    if not profile:
        raise HTTPException(404, f"No profile for {year}")
    return profile.model_dump()


@app.put("/years/{year}/profile")
def put_profile(year: int, body: ProfileBody) -> dict:
    repo.upsert_tax_year(conn, year, body.profile)
    repo.replace_checklist(conn, year, checklist_builder.build(body.profile))
    for folder in ("00_Tax_Returns", "01_Income", "02_Primary_Home", "03_Rental", "04_HSA", "05_Other", "99_Generated"):
        (DATA_ROOT / "years" / str(year) / folder).mkdir(parents=True, exist_ok=True)

    properties = expenses.ensure_properties(
        conn, year, [r.label for r in body.profile.rentals if r.label.strip()]
    )
    for prop in properties:
        (DATA_ROOT / "years" / str(year) / "03_Rental" / prop["label"] / "Expenses" / "imports").mkdir(
            parents=True, exist_ok=True
        )
        (DATA_ROOT / "years" / str(year) / "03_Rental" / prop["label"] / "Expenses" / "receipts").mkdir(
            parents=True, exist_ok=True
        )

    accounts = ledger.ensure_accounts(conn, year, body.profile.crypto_exchanges)

    return {
        "profile": body.profile.model_dump(),
        "checklist": repo.list_checklist(conn, year),
        "properties": properties,
        "crypto_accounts": accounts,
    }


# ---- checklist and dashboard -------------------------------------------

@app.get("/years/{year}/checklist")
def get_checklist(year: int) -> dict:
    return {"items": repo.list_checklist(conn, year), "readiness": repo.readiness(conn, year)}


@app.get("/years/{year}/dashboard")
def get_dashboard(year: int) -> dict:
    items = repo.list_checklist(conn, year)
    documents = repo.list_documents(conn, year)
    by_category: dict[str, list] = {}
    for item in items:
        by_category.setdefault(item["category"], []).append(item)
    return {
        "year": year,
        "readiness": repo.readiness(conn, year),
        "categories": by_category,
        "documents": documents,
        "needs_review": [d for d in documents if d["status"] in ("extracted", "error")],
        "issues": issues_engine.counts(conn, year),
        "gate": issues_engine.readiness(conn, year),
    }


# ---- documents ---------------------------------------------------------

@app.get("/doc-types")
def get_doc_types() -> dict:
    return {"doc_types": document_models.DOC_TYPES}


@app.post("/years/{year}/documents")
async def upload_document(
    year: int,
    file: UploadFile = File(...),
    password: str | None = Form(None),
) -> dict:
    if not repo.get_profile(conn, year):
        raise HTTPException(400, f"Set up a profile for {year} before adding documents.")

    staging = Path(tempfile.gettempdir()) / f"taxhub_{uuid.uuid4().hex}{Path(file.filename).suffix}"
    with staging.open("wb") as out:
        shutil.copyfileobj(file.file, out)

    try:
        return pipeline.ingest(conn, DATA_ROOT, year, staging, file.filename, password=password)
    except EncryptedPDFError as exc:
        staging.unlink(missing_ok=True)
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        staging.unlink(missing_ok=True)
        log.exception("ingest failed")
        raise HTTPException(500, f"Could not process {file.filename}: {exc}") from exc


@app.get("/years/{year}/documents")
def get_documents(year: int) -> dict:
    return {"documents": repo.list_documents(conn, year)}


@app.get("/years/{year}/documents/search")
def search_documents(year: int, q: str = Query(...), k: int = 10) -> dict:
    results = EmbeddingService(conn).search_documents(q, year, k)
    return {"query": q, "results": results, "semantic": EmbeddingService(conn).enabled()}


@app.get("/documents/{doc_id}")
def get_document(doc_id: int) -> dict:
    doc = repo.get_document(conn, doc_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    return doc


class FieldsBody(BaseModel):
    fields: dict
    doc_type: str | None = None
    source: str | None = None
    notes: str | None = None


@app.put("/documents/{doc_id}/fields")
def put_fields(doc_id: int, body: FieldsBody) -> dict:
    doc = repo.get_document(conn, doc_id)
    if not doc:
        raise HTTPException(404, "Document not found")

    updates: dict = {
        "extracted_json": json.dumps(body.fields),
        "status": "verified",
        "verified_at": datetime.now().isoformat(timespec="seconds"),
    }
    if body.doc_type:
        updates["doc_type"] = body.doc_type
    if body.source is not None:
        updates["source"] = body.source
    if body.notes is not None:
        updates["verification_notes"] = body.notes

    repo.update_document(conn, doc_id, **updates)
    repo.set_checklist_status_for_document(conn, doc_id, "verified")

    embeddings = EmbeddingService(conn)
    if embeddings.enabled():
        updated = repo.get_document(conn, doc_id)
        embeddings.upsert_document(
            doc_id,
            embeddings.document_text(
                updated["doc_type"], updated["source"], updated["original_filename"], updated["raw_text"]
            ),
        )
    return repo.get_document(conn, doc_id)


class ReextractBody(BaseModel):
    password: str | None = None


@app.post("/documents/{doc_id}/reextract")
def post_reextract(doc_id: int, body: ReextractBody | None = None) -> dict:
    try:
        pwd = body.password if body else None
        return pipeline.reextract(conn, DATA_ROOT, doc_id, password=pwd)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except EncryptedPDFError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/documents/{doc_id}/file")
def get_file(doc_id: int):
    doc = repo.get_document(conn, doc_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    return _serve_vault_file(Path(doc["file_path"]), doc["original_filename"])


@app.delete("/documents/{doc_id}")
def delete_document(doc_id: int) -> dict:
    doc = repo.get_document(conn, doc_id)
    if not doc:
        raise HTTPException(404, "Document not found")

    trash = DATA_ROOT / "years" / str(doc["tax_year"]) / "_trash"
    trash.mkdir(parents=True, exist_ok=True)
    source_path = Path(doc["file_path"])
    if source_path.exists():
        shutil.move(str(source_path), trash / source_path.name)

    EmbeddingService(conn).delete_document(doc_id)
    repo.unlink_document(conn, doc_id)
    repo.delete_document(conn, doc_id)
    return {"deleted": doc_id, "moved_to": str(trash)}


# ---- embeddings --------------------------------------------------------

@app.post("/embeddings/reindex")
def reindex(year: int | None = None) -> dict:
    embeddings = EmbeddingService(conn)
    embeddings.refresh_availability()
    if not embeddings.enabled():
        raise HTTPException(400, "Embeddings are unavailable. Pull nomic-embed-text and retry.")

    job_id = uuid.uuid4().hex[:8]
    sql = "SELECT id, doc_type, source, original_filename, raw_text FROM documents"
    params: tuple = ()
    if year is not None:
        sql += " WHERE tax_year = ?"
        params = (year,)
    rows = conn.execute(sql, params).fetchall()

    REINDEX_JOBS[job_id] = {"total": len(rows), "done": 0, "status": "running"}
    for row in rows:
        embeddings.upsert_document(
            row["id"],
            embeddings.document_text(
                row["doc_type"], row["source"], row["original_filename"], row["raw_text"]
            ),
        )
        REINDEX_JOBS[job_id]["done"] += 1
    REINDEX_JOBS[job_id]["status"] = "complete"
    return {"job_id": job_id, **REINDEX_JOBS[job_id]}


@app.get("/embeddings/reindex/{job_id}")
def reindex_status(job_id: str) -> dict:
    if job_id not in REINDEX_JOBS:
        raise HTTPException(404, "Unknown job")
    return {"job_id": job_id, **REINDEX_JOBS[job_id]}


# =======================================================================
# Milestone 2 — rental expenses
# =======================================================================

@app.get("/categories")
def get_categories() -> dict:
    return {
        "categories": [
            {
                "code": c.code,
                "line": c.line,
                "label": c.label,
                "hint": c.prompt_hint,
                "counts_toward_schedule_e": c.counts_toward_schedule_e,
            }
            for c in schedule_e.CATEGORIES
        ]
    }


@app.get("/years/{year}/properties")
def get_properties(year: int) -> dict:
    return {"properties": expenses.list_properties(conn, year)}


# ---- CSV import --------------------------------------------------------

@app.post("/years/{year}/expenses/preview")
async def preview_expenses(year: int, file: UploadFile = File(...)) -> dict:
    try:
        content = (await file.read()).decode("utf-8-sig", errors="replace")
        return {"filename": file.filename, **expenses.preview_csv(content)}
    except CSVImportError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/years/{year}/expenses/import")
async def import_expenses(
    year: int,
    file: UploadFile = File(...),
    property_id: int | None = Query(None),
    expenses_are_positive: bool | None = Query(None),
    include_income: bool = Query(False),
) -> dict:
    if not repo.get_profile(conn, year):
        raise HTTPException(400, f"Set up a profile for {year} first.")
    try:
        content = (await file.read()).decode("utf-8-sig", errors="replace")
        return expenses.import_csv(
            conn, DATA_ROOT, year, property_id, content, file.filename,
            expenses_are_positive=expenses_are_positive, include_income=include_income,
        )
    except CSVImportError as exc:
        raise HTTPException(400, str(exc)) from exc


class ManualTransaction(BaseModel):
    transaction_date: str
    amount: float
    description: str
    property_id: int | None = None
    category: str | None = None
    sub_label: str | None = None
    notes: str | None = None


@app.post("/years/{year}/transactions")
def create_transaction(year: int, body: ManualTransaction) -> dict:
    try:
        txn_id = expenses.add_manual_transaction(
            conn, year, body.property_id, body.transaction_date, body.amount,
            body.description, body.category, body.sub_label, body.notes,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return expenses.get_transaction(conn, txn_id)


# ---- categorization and review ----------------------------------------

@app.post("/years/{year}/expenses/categorize")
def categorize(year: int, limit: int = 500) -> dict:
    return expenses.categorize_pending(conn, year, limit)


@app.get("/years/{year}/transactions")
def get_transactions(
    year: int,
    property_id: int | None = None,
    category: str | None = None,
    needs_review: bool | None = None,
    search: str | None = None,
    limit: int = 500,
    offset: int = 0,
) -> dict:
    return expenses.list_transactions(
        conn, year, property_id, category, needs_review, search, limit, offset
    )


@app.get("/transactions/{txn_id}")
def get_transaction(txn_id: int) -> dict:
    txn = expenses.get_transaction(conn, txn_id)
    if not txn:
        raise HTTPException(404, "Transaction not found")
    return txn


class VerifyBody(BaseModel):
    category: str
    sub_label: str | None = None
    notes: str | None = None
    excluded: bool = False


@app.put("/transactions/{txn_id}/verify")
def verify_transaction(txn_id: int, body: VerifyBody) -> dict:
    try:
        return expenses.verify(conn, txn_id, body.category, body.sub_label, body.notes, body.excluded)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


class BulkVerifyBody(BaseModel):
    ids: list[int]
    category: str
    sub_label: str | None = None


@app.put("/transactions/verify-bulk")
def verify_bulk(body: BulkVerifyBody) -> dict:
    try:
        return {"updated": expenses.verify_bulk(conn, body.ids, body.category, body.sub_label)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/transactions/{txn_id}/similar")
def similar_transactions(txn_id: int, k: int = 5) -> dict:
    txn = expenses.get_transaction(conn, txn_id)
    if not txn:
        raise HTTPException(404, "Transaction not found")
    service = EmbeddingService(conn)
    if not service.enabled():
        return {"enabled": False, "neighbors": []}
    suggestion = service.suggest_category(txn["description"], txn["amount"], k)
    return {"enabled": True, "neighbors": suggestion["neighbors"] if suggestion else []}


# ---- rules -------------------------------------------------------------

@app.get("/years/{year}/rules")
def get_rules(year: int) -> dict:
    return {"rules": rules_engine.list_rules(conn, year)}


class RuleBody(BaseModel):
    match_value: str
    category: str
    match_type: str = "contains"
    sub_label: str | None = None
    property_id: int | None = None
    priority: int = 100
    apply_now: bool = True


@app.post("/years/{year}/rules")
def create_rule(year: int, body: RuleBody) -> dict:
    try:
        rule_id = rules_engine.create_rule(
            conn, body.match_value, body.category, body.match_type,
            body.sub_label, year, body.property_id, body.priority,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    applied = 0
    if body.apply_now:
        applied = expenses.categorize_pending(conn, year)["by_source"].get("rule", 0)
    return {"rule_id": rule_id, "applied_to": applied}


@app.delete("/rules/{rule_id}")
def delete_rule(rule_id: int) -> dict:
    rules_engine.delete_rule(conn, rule_id)
    return {"deleted": rule_id}


# ---- receipts ----------------------------------------------------------

@app.post("/years/{year}/receipts")
async def upload_receipt(
    year: int, file: UploadFile = File(...), property_id: int | None = Query(None)
) -> dict:
    staging = Path(tempfile.gettempdir()) / f"receipt_{uuid.uuid4().hex}{Path(file.filename).suffix}"
    with staging.open("wb") as out:
        shutil.copyfileobj(file.file, out)
    try:
        return receipts_module.ingest(conn, DATA_ROOT, year, property_id, staging, file.filename)
    except Exception as exc:
        staging.unlink(missing_ok=True)
        log.exception("receipt ingest failed")
        raise HTTPException(500, f"Could not read {file.filename}: {exc}") from exc


@app.get("/years/{year}/receipts")
def get_receipts(year: int, unlinked_only: bool = False) -> dict:
    return {"receipts": receipts_module.list_receipts(conn, year, unlinked_only)}


@app.get("/receipts/{receipt_id}/matches")
def receipt_matches(receipt_id: int) -> dict:
    return {"matches": receipts_module.suggest_matches(conn, receipt_id)}


class LinkBody(BaseModel):
    transaction_id: int | None


@app.put("/receipts/{receipt_id}/link")
def link_receipt(receipt_id: int, body: LinkBody) -> dict:
    try:
        return receipts_module.link(conn, receipt_id, body.transaction_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/receipts/{receipt_id}/file")
def receipt_file(receipt_id: int):
    receipt = receipts_module.get(conn, receipt_id)
    if not receipt:
        raise HTTPException(404, "Receipt not found")
    return _serve_vault_file(Path(receipt["file_path"]), receipt["original_filename"])


@app.delete("/receipts/{receipt_id}")
def delete_receipt(receipt_id: int) -> dict:
    receipts_module.delete(conn, receipt_id)
    return {"deleted": receipt_id}


# ---- summary -----------------------------------------------------------

@app.get("/years/{year}/schedule-e")
def schedule_e_summary(year: int, property_id: int | None = None) -> dict:
    return expenses.schedule_e_summary(conn, year, property_id)


@app.get("/years/{year}/capital-improvements")
def get_capital_improvements(year: int, property_id: int | None = None) -> dict:
    return {"improvements": expenses.capital_improvements(conn, year, property_id)}


# =======================================================================
# Milestone 3 — crypto ledger and Form 8949
# =======================================================================

@app.get("/years/{year}/crypto/accounts")
def crypto_accounts(year: int) -> dict:
    return {"accounts": ledger.list_accounts(conn, year)}


class AccountBody(BaseModel):
    label: str
    kind: str = "exchange"


@app.post("/years/{year}/crypto/accounts")
def create_crypto_account(year: int, body: AccountBody) -> dict:
    accounts = ledger.ensure_accounts(conn, year, [body.label])
    return {"accounts": accounts}


@app.post("/years/{year}/crypto/preview")
async def crypto_preview(year: int, file: UploadFile = File(...), fmt: str | None = Query(None)) -> dict:
    try:
        content = (await file.read()).decode("utf-8-sig", errors="replace")
        return {"filename": file.filename, **ledger.preview(content, fmt)}
    except CryptoParseError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/years/{year}/crypto/import")
async def crypto_import(
    year: int,
    file: UploadFile = File(...),
    account_id: int | None = Query(None),
    fmt: str | None = Query(None),
) -> dict:
    if not repo.get_profile(conn, year):
        raise HTTPException(400, f"Set up a profile for {year} first.")
    try:
        content = (await file.read()).decode("utf-8-sig", errors="replace")
        return ledger.import_csv(conn, DATA_ROOT, year, account_id, content, file.filename, fmt)
    except CryptoParseError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/years/{year}/crypto/transactions")
def crypto_transactions(
    year: int,
    kind: str | None = None,
    asset: str | None = None,
    needs_review: bool | None = None,
    needs_price: bool | None = None,
    limit: int = 500,
    offset: int = 0,
) -> dict:
    return ledger.list_transactions(
        conn, year, kind, asset, needs_review, needs_price, limit, offset
    )


class CryptoUpdateBody(BaseModel):
    kind: str | None = None
    asset: str | None = None
    quantity: float | None = None
    usd_value: float | None = None
    fee_usd: float | None = None
    counter_asset: str | None = None
    counter_quantity: float | None = None
    income_kind: str | None = None
    notes: str | None = None


@app.put("/crypto/transactions/{txn_id}")
def update_crypto_transaction(txn_id: int, body: CryptoUpdateBody) -> dict:
    try:
        return ledger.update_transaction(conn, txn_id, **body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/crypto/transactions/{txn_id}/verify")
def verify_crypto_transaction(txn_id: int) -> dict:
    txn = ledger.verify(conn, txn_id)
    if not txn:
        raise HTTPException(404, "Transaction not found")
    return txn


class CryptoBulkBody(BaseModel):
    ids: list[int]


@app.put("/crypto/transactions/verify-bulk")
def verify_crypto_bulk(body: CryptoBulkBody) -> dict:
    return {"updated": ledger.verify_bulk(conn, body.ids)}


# ---- transfers ---------------------------------------------------------

@app.post("/years/{year}/crypto/match-transfers")
def rematch_transfers(year: int) -> dict:
    return {"matched": ledger.match_transfers(conn, year)}


@app.get("/years/{year}/crypto/unmatched-transfers")
def get_unmatched_transfers(year: int) -> dict:
    return {"transfers": ledger.unmatched_transfers(conn, year)}


class LinkTransferBody(BaseModel):
    out_id: int
    in_id: int


@app.post("/crypto/transfers/link")
def link_transfer(body: LinkTransferBody) -> dict:
    try:
        return ledger.link_transfer(conn, body.out_id, body.in_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/crypto/transfers/{txn_id}/link")
def unlink_transfer(txn_id: int) -> dict:
    ledger.unlink_transfer(conn, txn_id)
    return {"unlinked": txn_id}


# ---- cost basis and output --------------------------------------------

@app.post("/years/{year}/crypto/recompute")
def recompute_basis(year: int, method: str = Query("fifo")) -> dict:
    try:
        return ledger.recompute(conn, year, method)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/years/{year}/crypto/summary")
def crypto_summary(year: int) -> dict:
    from crypto.basis import holdings, summary as basis_summary

    return {**basis_summary(conn, year), "holdings": holdings(conn, year)}


@app.get("/years/{year}/crypto/disposals")
def crypto_disposals(year: int, term: str | None = None) -> dict:
    sql = "SELECT * FROM crypto_disposals WHERE tax_year = ?"
    params: list = [year]
    if term:
        sql += " AND term = ?"
        params.append(term)
    sql += " ORDER BY disposed_at DESC, id DESC"
    return {"disposals": [dict(r) for r in conn.execute(sql, params)]}


@app.get("/crypto/disposals/{disposal_id}")
def disposal_detail(disposal_id: int) -> dict:
    from crypto.basis import disposal_detail as detail

    result = detail(conn, disposal_id)
    if not result:
        raise HTTPException(404, "Disposal not found")
    return result


@app.get("/years/{year}/crypto/form-8949/preview")
def preview_8949(year: int) -> dict:
    return form8949.preview(conn, year)


@app.post("/years/{year}/crypto/form-8949")
def generate_8949(year: int) -> dict:
    return form8949.generate(conn, DATA_ROOT, year)




# =======================================================================
# Milestone 4 — cross-checks, anomalies, and the Issues view
# =======================================================================

@app.post("/years/{year}/issues/evaluate")
def evaluate_issues(year: int) -> dict:
    return issues_engine.evaluate(conn, year)


@app.get("/years/{year}/issues")
def get_issues(
    year: int,
    status: str = "open",
    severity: str | None = None,
    category: str | None = None,
) -> dict:
    return {
        "issues": issues_engine.list_issues(conn, year, status, severity, category),
        "counts": issues_engine.counts(conn, year),
    }


@app.get("/years/{year}/readiness")
def get_readiness(year: int) -> dict:
    return issues_engine.readiness(conn, year)


class DismissBody(BaseModel):
    reason: str | None = None


@app.put("/issues/{issue_id}/dismiss")
def dismiss_issue(issue_id: int, body: DismissBody) -> dict:
    try:
        return issues_engine.dismiss(conn, issue_id, body.reason)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.put("/issues/{issue_id}/reopen")
def reopen_issue(issue_id: int) -> dict:
    try:
        return issues_engine.reopen(conn, issue_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/entities/{entity_type}/{entity_id}/issues")
def entity_issues(entity_type: str, entity_id: int) -> dict:
    return {"issues": issues_engine.for_entity(conn, entity_type, entity_id)}


@app.post("/years/{year}/snapshot")
def take_snapshot(year: int) -> dict:
    return issues_engine.snapshot_year(conn, year)


@app.get("/snapshots")
def get_snapshots() -> dict:
    return {"snapshots": snapshots.list_snapshots(conn)}




# =======================================================================
# Milestone 5 — the return-ready package
# =======================================================================

@app.get("/years/{year}/package/preview")
def preview_package(year: int) -> dict:
    return output_package.preview(conn, year)


@app.post("/years/{year}/package")
def build_package(year: int, export_anyway: bool = Query(False)) -> dict:
    try:
        return output_package.generate(conn, DATA_ROOT, year, export_anyway)
    except NotReadyError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        log.exception("package generation failed")
        raise HTTPException(500, f"Could not build the package: {exc}") from exc


@app.get("/years/{year}/packages")
def get_packages(year: int) -> dict:
    return {"packages": output_package.list_packages(conn, year)}


@app.get("/packages/{package_id}/files/{filename}")
def package_file(package_id: int, filename: str):
    row = conn.execute(
        "SELECT directory FROM output_packages WHERE id = ?", (package_id,)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Package not found")

    directory = Path(row["directory"]).resolve()
    path = (directory / filename).resolve()
    # Never serve outside the package directory, whatever the filename says.
    if not str(path).startswith(str(directory)) or not path.exists():
        raise HTTPException(404, "File not found")
    return FileResponse(path, filename=path.name)


# =======================================================================
# Milestone 6 (Track B) — carryforwards & rental depreciation schedules
# =======================================================================

@app.get("/years/{year}/carryforwards")
def get_carryforwards(year: int) -> dict:
    return cf.carryforward_summary(conn, year)


class CarryforwardBody(BaseModel):
    kind: str
    activity_name: str = ""
    prior_unallowed: float = 0.0
    current_year_change: float = 0.0
    allowed_this_year: float = 0.0
    source_form: str | None = None
    notes: str | None = None


@app.post("/years/{year}/carryforwards")
def save_carryforward(year: int, body: CarryforwardBody) -> dict:
    if not repo.get_profile(conn, year):
        raise HTTPException(400, f"Set up a profile for {year} first.")
    try:
        return cf.upsert_carryforward(
            conn,
            tax_year=year,
            kind=body.kind,
            activity_name=body.activity_name,
            prior_unallowed=body.prior_unallowed,
            current_year_change=body.current_year_change,
            allowed_this_year=body.allowed_this_year,
            source_form=body.source_form,
            notes=body.notes,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/carryforwards/{entry_id}")
def remove_carryforward(entry_id: int) -> dict:
    cf.delete_carryforward(conn, entry_id)
    return {"deleted": entry_id}


@app.post("/years/{year}/carryforwards/rollover")
def rollover_carryforwards(year: int) -> dict:
    if not repo.get_profile(conn, year):
        raise HTTPException(400, f"Set up a profile for {year} first.")
    return cf.rollover_carryforwards(conn, year)


@app.get("/years/{year}/depreciation")
def get_depreciation(year: int, property_id: int | None = None) -> dict:
    return cf.depreciation_summary(conn, year, property_id)


class DepreciationAssetBody(BaseModel):
    property_label: str
    description: str
    placed_in_service: str
    cost_basis: float
    asset_kind: str = "residential_rental"
    recovery_years: float | None = None
    prior_depreciation: float = 0.0
    property_id: int | None = None
    notes: str | None = None


@app.post("/years/{year}/depreciation")
def create_depreciation_asset(year: int, body: DepreciationAssetBody) -> dict:
    if not repo.get_profile(conn, year):
        raise HTTPException(400, f"Set up a profile for {year} first.")
    try:
        return cf.add_depreciation_asset(
            conn,
            tax_year=year,
            property_label=body.property_label,
            description=body.description,
            placed_in_service=body.placed_in_service,
            cost_basis=body.cost_basis,
            asset_kind=body.asset_kind,
            recovery_years=body.recovery_years,
            prior_depreciation=body.prior_depreciation,
            property_id=body.property_id,
            notes=body.notes,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/depreciation/{asset_id}")
def remove_depreciation_asset(asset_id: int) -> dict:
    cf.delete_depreciation_asset(conn, asset_id)
    return {"deleted": asset_id}


@app.post("/years/{year}/depreciation/rollover")
def rollover_depreciation(year: int) -> dict:
    if not repo.get_profile(conn, year):
        raise HTTPException(400, f"Set up a profile for {year} first.")
    return cf.rollover_depreciation_assets(conn, year)


# =======================================================================
# Multi-Country Tax Rules, Monthly YTD Snapshots & Forecast
# =======================================================================

class YTDSnapshotBody(BaseModel):
    month: str
    source_type: str = "manual"
    source_label: str = ""
    country_code: str | None = None
    wages_ytd: float = 0.0
    federal_withheld_ytd: float = 0.0
    state_withheld_ytd: float = 0.0
    pre_tax_retirement_ytd: float = 0.0
    hsa_ytd: float = 0.0
    st_gain_loss_ytd: float = 0.0
    lt_gain_loss_ytd: float = 0.0
    ordinary_dividends_ytd: float = 0.0
    qualified_dividends_ytd: float = 0.0
    interest_ytd: float = 0.0
    other_income_ytd: float = 0.0
    foreign_tax_paid_ytd: float = 0.0
    unrealized_gain_loss: float | None = None
    notes: str | None = None


class EstimatedPaymentBody(BaseModel):
    quarter: str = "Q1"
    jurisdiction: str | None = None
    country_code: str | None = None
    payment_date: str
    amount: float
    notes: str | None = None


@app.get("/tax-rules/countries")
def get_tax_rule_countries(year: int | None = None) -> dict:
    return {"countries": list_countries(year)}


@app.get("/years/{year}/ytd-snapshots")
def get_ytd_snapshots(year: int, country: str | None = None) -> dict:
    return {"snapshots": forecast_engine.list_ytd_snapshots(conn, year, country)}


@app.post("/years/{year}/ytd-snapshots")
def save_ytd_snapshot(year: int, body: YTDSnapshotBody) -> dict:
    try:
        return forecast_engine.upsert_ytd_snapshot(conn, year, body.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/ytd-snapshots/{snapshot_id}")
def remove_ytd_snapshot(snapshot_id: int) -> dict:
    forecast_engine.delete_ytd_snapshot(conn, snapshot_id)
    return {"deleted": snapshot_id}


@app.post("/years/{year}/ytd-snapshots/import-csv")
async def import_ytd_csv(
    year: int,
    file: UploadFile = File(...),
    source_label: str = Form("Robinhood"),
    month: str | None = Form(None),
    country_code: str | None = Form(None),
) -> dict:
    raw = await file.read()
    content = raw.decode("utf-8", errors="replace")
    try:
        return forecast_engine.import_broker_csv_to_ytd(
            conn,
            year,
            content,
            source_label=source_label,
            month=month or None,
            country_code=country_code or None,
        )
    except (CryptoParseError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/years/{year}/ytd-snapshots/sync-docs")
def sync_ytd_docs(year: int) -> dict:
    try:
        return forecast_engine.sync_verified_docs_to_ytd(conn, year)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/years/{year}/estimated-payments")
def get_estimated_payments(year: int, country: str | None = None) -> dict:
    return {"payments": forecast_engine.list_estimated_payments(conn, year, country)}


@app.post("/years/{year}/estimated-payments")
def create_estimated_payment(year: int, body: EstimatedPaymentBody) -> dict:
    try:
        return forecast_engine.add_estimated_payment(conn, year, body.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/estimated-payments/{payment_id}")
def remove_estimated_payment(payment_id: int) -> dict:
    forecast_engine.delete_estimated_payment(conn, payment_id)
    return {"deleted": payment_id}


@app.get("/years/{year}/forecast")
def get_year_forecast(year: int, country: str | None = None, annualize: bool = True) -> dict:
    try:
        return forecast_engine.compute_year_forecast(
            conn, year, country_code=country, annualize=annualize
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


# =======================================================================
# LLM connector settings (Local open-model servers + opt-in Cloud & Hybrid)
# =======================================================================

class LLMSettingsBody(BaseModel):
    provider: str = "ollama"
    preset: str = "ollama"
    base_url: str = llm.DEFAULT_OLLAMA_URL
    extract_model: str = ""
    classify_model: str = ""
    vision_model: str = ""
    embed_model: str = ""
    api_key: str = ""
    clear_api_key: bool = False
    cloud_consent_accepted: bool = False
    redact_pii_for_cloud: bool = True
    custom_redaction_terms: list[str] = []
    hybrid_local_enabled: bool = False
    hybrid_local_vision: bool = True
    hybrid_local_embed: bool = True
    local_fallback_provider: str = "openai_compatible"
    local_fallback_preset: str = "lmstudio"
    local_fallback_base_url: str = llm.DEFAULT_LMSTUDIO_URL
    local_fallback_vision_model: str = ""
    local_fallback_embed_model: str = ""


def _build_llm_config(body: LLMSettingsBody, keep_local_key: bool = True) -> tuple[llm.LLMConfig, str | None]:
    raw_key = (body.api_key or "").strip()
    is_masked = raw_key == "••••••••"
    is_cloud = (body.provider or "").strip().lower() in llm.CLOUD_PROVIDERS

    if is_cloud:
        # Cloud keys never live inside LLMConfig / SQLite; pass fresh key only as transient override.
        local_key = ""
        transient_key = None if (not raw_key or is_masked) else raw_key
    else:
        local_key = llm.get_config().api_key if (is_masked and keep_local_key) else raw_key
        transient_key = None if (not raw_key or is_masked) else raw_key

    try:
        cfg = llm.LLMConfig(
            provider=body.provider,
            preset=body.preset,
            base_url=body.base_url,
            extract_model=body.extract_model,
            classify_model=body.classify_model,
            vision_model=body.vision_model,
            embed_model=body.embed_model,
            api_key=local_key,
            cloud_consent_accepted=body.cloud_consent_accepted,
            redact_pii_for_cloud=body.redact_pii_for_cloud,
            custom_redaction_terms=body.custom_redaction_terms,
            hybrid_local_enabled=body.hybrid_local_enabled,
            hybrid_local_vision=body.hybrid_local_vision,
            hybrid_local_embed=body.hybrid_local_embed,
            local_fallback_provider=body.local_fallback_provider,
            local_fallback_preset=body.local_fallback_preset,
            local_fallback_base_url=body.local_fallback_base_url,
            local_fallback_vision_model=body.local_fallback_vision_model,
            local_fallback_embed_model=body.local_fallback_embed_model,
        )
    except (llm.LoopbackViolationError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return cfg, transient_key


def _all_key_statuses() -> dict[str, dict]:
    return {
        prov: llm.key_status(prov)
        for prov in ("google_gemini", "anthropic", "openai_compatible")
    }


@app.get("/settings/llm")
def get_llm_settings() -> dict:
    cfg = llm.get_config()
    return {
        "config": cfg.to_dict(redact_api_key=True),
        "presets": list(llm.PRESETS.values()),
        "status": llm.health(cfg),
        "key_statuses": _all_key_statuses(),
        "keyring_available": llm.keyring_available(),
        "model_usage": llm.MODEL_USAGE_STEPS,
    }


@app.put("/settings/llm")
def save_llm_settings(body: LLMSettingsBody) -> dict:
    prev = llm.get_config()
    cfg, fresh_key = _build_llm_config(body)

    if cfg.is_cloud and not cfg.cloud_consent_accepted:
        raise HTTPException(
            400,
            "Explicit opt-in consent is required before enabling a cloud model provider.",
        )

    if body.clear_api_key:
        llm.delete_api_key(cfg.provider)
    elif cfg.is_cloud and fresh_key:
        try:
            llm.set_api_key(cfg.provider, fresh_key)
        except llm.KeyringUnavailableError as exc:
            raise HTTPException(400, str(exc)) from exc

    llm.save_config_to_db(conn, cfg)

    prev_embed = llm.active_model_for("embed", prev)
    next_embed = llm.active_model_for("embed", cfg)
    if prev_embed != next_embed:
        connection.reset_vector_space(conn)
        if next_embed:
            connection.set_setting(conn, "embed_model", next_embed)

    return {
        "config": cfg.to_dict(redact_api_key=True),
        "status": llm.health(cfg),
        "key_statuses": _all_key_statuses(),
        "keyring_available": llm.keyring_available(),
    }


@app.post("/settings/llm/test")
def test_llm_settings(body: LLMSettingsBody) -> dict:
    cfg, transient_key = _build_llm_config(body)
    return llm.health(cfg, api_key_override=transient_key)


@app.delete("/settings/llm/api-key/{provider}")
def clear_llm_api_key(provider: str) -> dict:
    if provider not in ("google_gemini", "anthropic", "openai_compatible"):
        raise HTTPException(400, f"Unknown provider '{provider}'.")
    llm.delete_api_key(provider)
    return {"cleared": provider, "key_statuses": _all_key_statuses()}


# =======================================================================
# Local Authentication & Encrypted Vault Lock
# =======================================================================

class AuthSetupBody(BaseModel):
    passphrase: str
    idle_timeout_minutes: int = 15
    encrypt_vault: bool = False
    keychain_unlock: bool = False


class AuthUnlockBody(BaseModel):
    passphrase: str | None = None
    use_keychain: bool = False


class AuthSettingsBody(BaseModel):
    current_passphrase: str
    new_passphrase: str | None = None
    idle_timeout_minutes: int | None = None
    encrypt_vault: bool | None = None
    keychain_unlock: bool | None = None
    disable_auth: bool = False


@app.get("/auth/status")
def get_auth_status() -> dict:
    return auth.status(conn)


@app.post("/auth/setup")
def post_auth_setup(body: AuthSetupBody) -> dict:
    try:
        vkey = auth.setup_auth(
            conn,
            passphrase=body.passphrase,
            idle_timeout_minutes=body.idle_timeout_minutes,
            encrypt_vault=body.encrypt_vault,
            keychain_unlock=body.keychain_unlock,
        )
    except auth.AuthError as exc:
        raise HTTPException(400, str(exc)) from exc

    migration = (
        vault.migrate_tracked_files(conn, "encrypt_all", new_key=vkey)
        if body.encrypt_vault
        else {"action": "none", "processed": 0, "skipped": 0, "errors": 0}
    )
    return {"status": auth.status(conn), "migration": migration}


@app.post("/auth/unlock")
def post_auth_unlock(body: AuthUnlockBody) -> dict:
    try:
        auth.unlock(conn, passphrase=body.passphrase, use_keychain=body.use_keychain)
    except auth.AuthError as exc:
        raise HTTPException(401, str(exc)) from exc
    return {"status": auth.status(conn)}


@app.post("/auth/lock")
def post_auth_lock() -> dict:
    auth.lock()
    return {"status": auth.status(conn)}


@app.put("/auth/settings")
def put_auth_settings(body: AuthSettingsBody) -> dict:
    if auth.STATE.check_idle_lock(conn) and not body.current_passphrase:
        raise HTTPException(423, "Unlock Tax Document Hub first.")
    try:
        result = auth.update_settings(
            conn,
            current_passphrase=body.current_passphrase,
            new_passphrase=body.new_passphrase or None,
            idle_timeout_minutes=body.idle_timeout_minutes,
            encrypt_vault=body.encrypt_vault,
            keychain_unlock=body.keychain_unlock,
            disable_auth=body.disable_auth,
        )
    except auth.AuthError as exc:
        raise HTTPException(400, str(exc)) from exc

    migration = vault.migrate_tracked_files(
        conn,
        action=result["action"],
        old_key=result["old_key"],
        new_key=result["new_key"],
    )
    return {"status": auth.status(conn), "migration": migration}


# =======================================================================
# MCP Connectors & Curated Marketplace (Preview-Before-Import YTD Sync)
# =======================================================================

class MCPConnectorBody(BaseModel):
    id: str = ""
    name: str
    transport: str = "stdio"
    enabled: bool = True
    read_only: bool = True
    command: str = ""
    args: list[str] = []
    cwd: str | None = None
    env_keys: list[str] = []
    url: str = ""
    allow_remote: bool = False
    remote_consent_accepted: bool = False
    catalog_id: str | None = None
    source_label: str = ""
    country_code: str = "US"
    notes: str = ""
    secrets: dict[str, str] = {}


class MCPPreviewBody(BaseModel):
    tax_year: int
    month: str | None = None


class MCPCommitYTDBody(BaseModel):
    snapshot: dict


@app.get("/mcp/catalog")
def get_mcp_catalog() -> dict:
    return {"catalog": mcp_hub.get_marketplace_catalog()}


@app.get("/mcp/connectors")
def get_mcp_connectors() -> dict:
    connectors = mcp_hub.load_connectors(conn)
    return {
        "connectors": [
            {**c.to_dict(), "secrets": mcp_hub.connector_secret_status(c)}
            for c in connectors
        ]
    }


@app.post("/mcp/connectors")
def save_mcp_connector(body: MCPConnectorBody) -> dict:
    try:
        connector = mcp_hub.MCPConnector(
            id=body.id or body.name,
            name=body.name,
            transport=body.transport,
            enabled=body.enabled,
            read_only=body.read_only,
            command=body.command,
            args=body.args,
            cwd=body.cwd,
            env_keys=body.env_keys,
            url=body.url,
            allow_remote=body.allow_remote,
            remote_consent_accepted=body.remote_consent_accepted,
            catalog_id=body.catalog_id,
            source_label=body.source_label,
            country_code=body.country_code,
            notes=body.notes,
        )
    except (mcp_hub.MCPSecurityError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc

    for key_name, secret_val in (body.secrets or {}).items():
        cleaned = (secret_val or "").strip()
        if not cleaned or cleaned == "••••••••":
            continue
        try:
            mcp_hub.set_connector_secret(connector.id, key_name, cleaned)
        except llm.KeyringUnavailableError as exc:
            raise HTTPException(400, str(exc)) from exc

    saved = mcp_hub.upsert_connector(conn, connector)
    return {
        "connector": {**saved.to_dict(), "secrets": mcp_hub.connector_secret_status(saved)}
    }


@app.delete("/mcp/connectors/{connector_id}")
def remove_mcp_connector(connector_id: str) -> dict:
    deleted = mcp_hub.delete_connector(conn, connector_id)
    if not deleted:
        raise HTTPException(404, f"MCP connector '{connector_id}' not found.")
    return {"deleted": connector_id}


@app.post("/mcp/connectors/{connector_id}/test")
def test_mcp_connector(connector_id: str) -> dict:
    connector = mcp_hub.get_connector(conn, connector_id)
    if not connector:
        raise HTTPException(404, f"MCP connector '{connector_id}' not found.")
    return mcp_hub.probe_connector(connector)


@app.post("/mcp/connectors/{connector_id}/preview-ytd")
def preview_mcp_ytd(connector_id: str, body: MCPPreviewBody) -> dict:
    connector = mcp_hub.get_connector(conn, connector_id)
    if not connector:
        raise HTTPException(404, f"MCP connector '{connector_id}' not found.")
    try:
        return mcp_hub.preview_ytd_import(connector, body.tax_year, month=body.month)
    except (mcp_hub.MCPClientError, mcp_hub.MCPSecurityError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/years/{year}/mcp/import-ytd")
def commit_mcp_ytd(year: int, body: MCPCommitYTDBody) -> dict:
    try:
        return mcp_hub.commit_ytd_import(conn, year, body.snapshot)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def main() -> None:
    if "--mcp-broker-stdio" in sys.argv[1:]:
        remaining = [arg for arg in sys.argv[1:] if arg != "--mcp-broker-stdio"]
        from mcp_hub.broker_stdio import run_stdio_server

        run_stdio_server(remaining)
        return

    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=int(os.environ.get("TAXHUB_PORT", 8756)))
    parser.add_argument("--data-root", default=os.environ.get("TAXHUB_DATA_ROOT", str(DATA_ROOT)))
    args = parser.parse_args()

    startup(Path(args.data_root).expanduser())
    log.info("data root: %s", DATA_ROOT)

    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")


if __name__ == "__main__":
    main()
