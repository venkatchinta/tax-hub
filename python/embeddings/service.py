"""Local embedding service backed by nomic-embed-text via Ollama.

Every method degrades to a no-op when the model or the sqlite-vec extension is
unavailable. Nothing in the ingestion pipeline may fail because of embeddings.
"""
from __future__ import annotations

import hashlib
import logging
import math
import sqlite3

import ollama_client as ollama
from db.connection import get_embed_dim, reset_vector_space, vec_available

log = logging.getLogger(__name__)

MAX_EMBED_CHARS = 8_000
DUPLICATE_DISTANCE = 0.05
SIMILARITY_DISTANCE = 0.10


class EmbeddingService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._model_present: bool | None = None

    # ---- availability -------------------------------------------------

    def enabled(self) -> bool:
        if not vec_available():
            return False
        if self._model_present is None:
            self._model_present = ollama.health().get("embed_model_present", False)
        return self._model_present

    def refresh_availability(self) -> None:
        self._model_present = None

    # ---- embedding ----------------------------------------------------

    def embed(self, text: str) -> list[float] | None:
        if not self.enabled() or not text.strip():
            return None
        vec = ollama.embed(text[:MAX_EMBED_CHARS])
        if vec is None:
            return None
        expected_dim = get_embed_dim(self.conn)
        if len(vec) != expected_dim:
            has_docs = self.conn.execute("SELECT COUNT(*) c FROM document_embeddings_meta").fetchone()["c"]
            has_txns = self.conn.execute("SELECT COUNT(*) c FROM transaction_embeddings_meta").fetchone()["c"]
            if has_docs == 0 and has_txns == 0:
                log.info("adapting empty vector space from dim %s -> %s", expected_dim, len(vec))
                reset_vector_space(self.conn, dim=len(vec))
            else:
                log.warning("embedding dim %s != expected %s; discarding", len(vec), expected_dim)
                return None
        return _normalize(vec)

    # ---- documents ----------------------------------------------------

    @staticmethod
    def document_text(doc_type: str | None, source: str | None, filename: str, raw_text: str | None) -> str:
        return " | ".join(
            [doc_type or "unknown", source or "", filename, (raw_text or "")[:2000]]
        )

    def upsert_document(self, document_id: int, text: str) -> bool:
        """Embed and store. Returns True when a vector was written."""
        if not self.enabled():
            return False
        text_hash = _hash(text)
        row = self.conn.execute(
            "SELECT text_hash FROM document_embeddings_meta WHERE document_id = ?", (document_id,)
        ).fetchone()
        if row and row["text_hash"] == text_hash:
            return False  # unchanged; skip the model call entirely

        vec = self.embed(text)
        if vec is None:
            return False

        self.conn.execute("DELETE FROM vec_documents WHERE document_id = ?", (document_id,))
        self.conn.execute(
            "INSERT INTO vec_documents(document_id, embedding) VALUES (?, ?)",
            (document_id, _serialize(vec)),
        )
        embed_model_name = ollama.active_model("embed") or ollama.MODEL_EMBED
        self.conn.execute(
            "INSERT INTO document_embeddings_meta(document_id, model, source_text, text_hash) "
            "VALUES (?,?,?,?) ON CONFLICT(document_id) DO UPDATE SET "
            "model=excluded.model, source_text=excluded.source_text, "
            "text_hash=excluded.text_hash, created_at=datetime('now')",
            (document_id, embed_model_name, text, text_hash),
        )
        self.conn.commit()
        return True

    def delete_document(self, document_id: int) -> None:
        if vec_available():
            self.conn.execute("DELETE FROM vec_documents WHERE document_id = ?", (document_id,))
        self.conn.execute("DELETE FROM document_embeddings_meta WHERE document_id = ?", (document_id,))
        self.conn.commit()

    def search_documents(self, query: str, tax_year: int | None, k: int = 10) -> list[dict]:
        """Semantic search. Falls back to a LIKE scan when embeddings are off."""
        if not self.enabled():
            return self._fallback_search(query, tax_year, k)
        vec = self.embed(query)
        if vec is None:
            return self._fallback_search(query, tax_year, k)

        rows = self.conn.execute(
            "SELECT document_id, distance FROM vec_documents "
            "WHERE embedding MATCH ? AND k = ? ORDER BY distance",
            (_serialize(vec), k),
        ).fetchall()
        return self._hydrate(rows, "document_id", tax_year)

    def find_near_duplicate(self, document_id: int, tax_year: int, file_hash: str) -> dict | None:
        """Catch a re-scanned or renamed copy that exact hashing misses."""
        if not self.enabled():
            return None
        row = self.conn.execute(
            "SELECT embedding FROM vec_documents WHERE document_id = ?", (document_id,)
        ).fetchone()
        if not row:
            return None

        neighbors = self.conn.execute(
            "SELECT document_id, distance FROM vec_documents "
            "WHERE embedding MATCH ? AND k = 5 ORDER BY distance",
            (row["embedding"],),
        ).fetchall()

        for n in neighbors:
            if n["document_id"] == document_id or n["distance"] >= DUPLICATE_DISTANCE:
                continue
            doc = self.conn.execute(
                "SELECT id, original_filename, file_hash, tax_year FROM documents WHERE id = ?",
                (n["document_id"],),
            ).fetchone()
            if doc and doc["tax_year"] == tax_year and doc["file_hash"] != file_hash:
                return {"id": doc["id"], "filename": doc["original_filename"], "distance": n["distance"]}
        return None

    # ---- transactions (Milestone 2) ------------------------------------

    @staticmethod
    def transaction_text(description: str | None, amount: float, category: str | None) -> str:
        return " | ".join([description or "", f"{amount:.2f}", category or ""])

    def upsert_transaction(self, transaction_id: int, text: str) -> bool:
        if not self.enabled():
            return False
        text_hash = _hash(text)
        row = self.conn.execute(
            "SELECT text_hash FROM transaction_embeddings_meta WHERE transaction_id = ?",
            (transaction_id,),
        ).fetchone()
        if row and row["text_hash"] == text_hash:
            return False

        vec = self.embed(text)
        if vec is None:
            return False

        self.conn.execute("DELETE FROM vec_transactions WHERE transaction_id = ?", (transaction_id,))
        self.conn.execute(
            "INSERT INTO vec_transactions(transaction_id, embedding) VALUES (?, ?)",
            (transaction_id, _serialize(vec)),
        )
        embed_model_name = ollama.active_model("embed") or ollama.MODEL_EMBED
        self.conn.execute(
            "INSERT INTO transaction_embeddings_meta(transaction_id, model, source_text, text_hash) "
            "VALUES (?,?,?,?) ON CONFLICT(transaction_id) DO UPDATE SET "
            "model=excluded.model, source_text=excluded.source_text, "
            "text_hash=excluded.text_hash, created_at=datetime('now')",
            (transaction_id, embed_model_name, text, text_hash),
        )
        self.conn.commit()
        return True

    def suggest_category(self, description: str, amount: float, k: int = 5) -> dict | None:
        """Nearest-neighbor category suggestion from verified transactions.

        Returns a suggestion only. The caller must still leave needs_review = 1.
        """
        if not self.enabled():
            return None
        vec = self.embed(self.transaction_text(description, amount, None))
        if vec is None:
            return None

        rows = self.conn.execute(
            "SELECT transaction_id, distance FROM vec_transactions "
            "WHERE embedding MATCH ? AND k = ? ORDER BY distance",
            (_serialize(vec), k),
        ).fetchall()
        if not rows:
            return None

        neighbors = []
        for r in rows:
            t = self.conn.execute(
                "SELECT id, description, amount, category, user_verified "
                "FROM transactions WHERE id = ? AND user_verified = 1",
                (r["transaction_id"],),
            ).fetchone()
            if t and t["category"]:
                neighbors.append({**dict(t), "distance": r["distance"]})

        if not neighbors or neighbors[0]["distance"] >= SIMILARITY_DISTANCE:
            return None

        counts: dict[str, int] = {}
        for n in neighbors:
            counts[n["category"]] = counts.get(n["category"], 0) + 1
        top_category, count = max(counts.items(), key=lambda kv: kv[1])
        if count < 3:
            return None

        return {
            "category": top_category,
            "confidence": round(1.0 - neighbors[0]["distance"], 3),
            "suggestion_source": "similarity",
            "neighbors": neighbors,
        }

    # ---- helpers -------------------------------------------------------

    def _fallback_search(self, query: str, tax_year: int | None, k: int) -> list[dict]:
        sql = (
            "SELECT id, tax_year, doc_type, source, original_filename, status "
            "FROM documents WHERE (raw_text LIKE ? OR original_filename LIKE ? OR source LIKE ?)"
        )
        params: list = [f"%{query}%"] * 3
        if tax_year is not None:
            sql += " AND tax_year = ?"
            params.append(tax_year)
        sql += " LIMIT ?"
        params.append(k)
        return [{**dict(r), "distance": None} for r in self.conn.execute(sql, params).fetchall()]

    def _hydrate(self, rows, id_field: str, tax_year: int | None) -> list[dict]:
        out = []
        for r in rows:
            doc = self.conn.execute(
                "SELECT id, tax_year, doc_type, source, original_filename, status "
                "FROM documents WHERE id = ?",
                (r[id_field],),
            ).fetchone()
            if doc and (tax_year is None or doc["tax_year"] == tax_year):
                out.append({**dict(doc), "distance": round(r["distance"], 4)})
        return out


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec] if norm else vec


def _serialize(vec: list[float]) -> bytes:
    import struct

    return struct.pack(f"{len(vec)}f", *vec)
