"""The document ingestion pipeline.

Order of operations (SPEC_M1 §8, plus step 9.5 from the embeddings addendum):
  1. hash        2. text/vision     3. classify      4. schema route
  5. extract     6. validate        7. file placement
  8. checklist match                9. persist       9.5 embed + duplicate check
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
from pathlib import Path

from db import repository as repo
from embeddings.service import EmbeddingService
from extractors.ollama_extractor import OllamaExtractor
from extractors.pdf_text import EncryptedPDFError
from extractors import validators
from security import auth, vault

log = logging.getLogger(__name__)

PASSWORD_REQUIRED_NOTE = (
    "This PDF is password-protected. Open it in Document Review and enter its password "
    "to unlock and read it (the password is used once in memory and never saved)."
)

CATEGORY_FOLDER = {
    "returns": "00_Tax_Returns",
    "income": "01_Income",
    "primary_home": "02_Primary_Home",
    "rental": "03_Rental",
    "hsa": "04_HSA",
    "other": "05_Other",
}


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _slug(text: str, limit: int = 40) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", text or "").strip("_")
    return cleaned[:limit] or "document"


def _destination(data_root: Path, year: int, doc_type: str, source: str | None, original: str) -> Path:
    category = repo.category_for(doc_type)
    folder = data_root / "years" / str(year) / CATEGORY_FOLDER.get(category, "05_Other")
    folder.mkdir(parents=True, exist_ok=True)

    suffix = Path(original).suffix.lower() or ".pdf"
    name = f"{_slug(doc_type)}_{_slug(source or 'unknown')}_{year}"
    candidate = folder / f"{name}{suffix}"
    counter = 2
    while candidate.exists():
        candidate = folder / f"{name}_{counter}{suffix}"
        counter += 1
    return candidate


def _read_text(extractor: OllamaExtractor, path: Path, password: str | None) -> tuple[str, bool]:
    # Only pass password when provided so 2-arg test stubs keep working unchanged.
    if password is not None:
        return extractor.read_text(path, password=password)
    return extractor.read_text(path)


def ingest(
    conn,
    data_root: Path,
    year: int,
    staged_file: Path,
    original_filename: str,
    password: str | None = None,
) -> dict:
    """Ingest one document. Returns the full document record."""
    digest = file_hash(staged_file)

    existing = repo.find_by_hash(conn, digest)
    if existing:
        log.info("duplicate file hash; returning existing document %s", existing["id"])
        staged_file.unlink(missing_ok=True)
        return {**repo.get_document(conn, existing["id"]), "already_ingested": True}

    extractor = OllamaExtractor()

    # Steps 2-3: text (with vision fallback) and classification
    password_required = False
    try:
        text, used_vision = _read_text(extractor, staged_file, password)
    except EncryptedPDFError as exc:
        if password is not None and exc.wrong_password:
            staged_file.unlink(missing_ok=True)
            raise
        text, used_vision = "", False
        password_required = True

    doc_type, classify_confidence = extractor.classify(text) if text else ("unknown", 0.0)

    # Steps 4-5: schema routing and structured extraction
    result = extractor.extract(text, doc_type) if text else None

    if password_required:
        fields = {"_password_required": True}
    else:
        fields = result.fields if result else {}
    source = fields.get("payer_name")
    status = "error" if password_required or (result and result.error) or not text else "extracted"

    # Step 6: deterministic validation
    notes: list[str] = []
    if password_required:
        notes.append(PASSWORD_REQUIRED_NOTE)
    elif not text:
        notes.append("No text could be read from this file. Try a clearer scan.")
    if used_vision:
        notes.append("Read with the vision model — check every figure against the original.")
    if classify_confidence and classify_confidence < 0.7:
        notes.append(f"Document type identified with low confidence ({classify_confidence:.0%}).")
    if result and not result.error:
        prior = repo.prior_year_fields(conn, year, doc_type, source)
        notes += validators.validate(doc_type, fields, year, prior)

    # Step 7: move the file into its permanent home (encrypt at rest if vault is active)
    destination = _destination(data_root, year, doc_type, source, original_filename)
    shutil.move(str(staged_file), destination)
    if auth.is_vault_encryption_enabled(conn):
        vkey = auth.get_vault_key()
        if vkey:
            vault.encrypt_file(destination, vkey)

    # Step 9: persist
    doc_id = repo.insert_document(
        conn,
        tax_year=year,
        file_path=str(destination),
        file_hash=digest,
        original_filename=original_filename,
        doc_type=doc_type,
        source=source,
        status=status,
        extracted_json=json.dumps(fields),
        raw_text=text[:10_000],
        extraction_model=result.model_used if result else None,
        extraction_confidence=result.confidence if result else 0.0,
        verification_notes="\n".join(notes) if notes else None,
    )

    # Step 8: link to the expected checklist row
    if not password_required:
        repo.match_checklist_item(conn, year, doc_id, doc_type, source)

    # Step 9.5: embed, then look for a near-duplicate the hash check would miss
    embeddings = EmbeddingService(conn)
    if embeddings.enabled() and not password_required:
        try:
            embeddings.upsert_document(
                doc_id, embeddings.document_text(doc_type, source, original_filename, text)
            )
            duplicate = embeddings.find_near_duplicate(doc_id, year, digest)
            if duplicate:
                notes.append(
                    f"Possible duplicate of document #{duplicate['id']} ({duplicate['filename']})."
                )
                repo.update_document(conn, doc_id, verification_notes="\n".join(notes))
        except Exception as exc:  # embeddings must never break ingestion
            log.warning("embedding step failed for document %s: %s", doc_id, exc)

    return repo.get_document(conn, doc_id)


def reextract(conn, data_root: Path, doc_id: int, password: str | None = None) -> dict:
    """Re-run extraction on a stored document, e.g. after a model upgrade or PDF unlock."""
    doc = repo.get_document(conn, doc_id)
    if not doc:
        raise FileNotFoundError(f"document {doc_id} not found")

    path = Path(doc["file_path"])
    if not path.exists():
        raise FileNotFoundError(f"file missing on disk: {path}")

    extractor = OllamaExtractor()
    password_required = False
    try:
        text, used_vision = _read_text(extractor, path, password)
    except EncryptedPDFError as exc:
        if password is not None and exc.wrong_password:
            raise
        text, used_vision = "", False
        password_required = True

    doc_type, confidence = extractor.classify(text) if text else ("unknown", 0.0)
    result = extractor.extract(text, doc_type) if text else None

    if password_required:
        fields = {"_password_required": True}
    else:
        fields = result.fields if result else {}
    source = fields.get("payer_name")
    notes: list[str] = []
    if password_required:
        notes.append(PASSWORD_REQUIRED_NOTE)
    elif not text:
        notes.append("No text could be read from this file. Try a clearer scan.")
    if used_vision:
        notes.append("Read with the vision model — check every figure against the original.")
    if confidence and confidence < 0.7:
        notes.append(f"Document type identified with low confidence ({confidence:.0%}).")
    if result and not result.error:
        prior = repo.prior_year_fields(conn, doc["tax_year"], doc_type, source)
        notes += validators.validate(doc_type, fields, doc["tax_year"], prior)

    repo.update_document(
        conn,
        doc_id,
        doc_type=doc_type,
        source=source,
        status="error" if password_required or (result and result.error) or not text else "extracted",
        extracted_json=json.dumps(fields),
        raw_text=text[:10_000],
        extraction_model=result.model_used if result else None,
        extraction_confidence=result.confidence if result else 0.0,
        verification_notes="\n".join(notes) if notes else None,
        verified_at=None,
    )

    if not password_required:
        linked = conn.execute(
            "SELECT id FROM checklist_items WHERE document_id = ?", (doc_id,)
        ).fetchone()
        if linked:
            repo.set_checklist_status_for_document(conn, doc_id, "received")
        else:
            repo.match_checklist_item(conn, doc["tax_year"], doc_id, doc_type, source)

        embeddings = EmbeddingService(conn)
        if embeddings.enabled():
            embeddings.upsert_document(
                doc_id, embeddings.document_text(doc_type, source, doc["original_filename"], text)
            )

    return repo.get_document(conn, doc_id)
