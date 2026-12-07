"""PDF text extraction. Falls back to page rasterization for scanned documents.

Supports password-protected PDFs when a one-time unlock password is supplied in
memory. Passwords are never logged or persisted to disk.
"""
from __future__ import annotations

import logging
from pathlib import Path

from security import auth, vault

log = logging.getLogger(__name__)

MIN_USABLE_CHARS = 50
RASTER_DPI = 200
MAX_VISION_PAGES = 6
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"}


class EncryptedPDFError(RuntimeError):
    """Raised when a PDF requires a password or the supplied password failed."""

    def __init__(self, message: str, *, wrong_password: bool = False) -> None:
        super().__init__(message)
        self.wrong_password = wrong_password


def is_encrypted(path: Path) -> bool:
    """Return True if the file is a password-protected PDF."""
    if path.suffix.lower() in IMAGE_SUFFIXES:
        return False
    try:
        import fitz  # PyMuPDF
    except ImportError:
        return False
    try:
        with vault.decrypted_temp_copy(path, auth.get_vault_key()) as plain_path:
            with fitz.open(plain_path) as doc:
                return bool(doc.needs_pass)
    except Exception:
        return False


def _open_fitz_unlocked(path: Path, password: str | None):
    """Open a PDF with PyMuPDF and unlock it if encrypted, raising EncryptedPDFError otherwise."""
    import fitz  # PyMuPDF

    doc = fitz.open(path)
    if doc.needs_pass:
        if not password:
            doc.close()
            raise EncryptedPDFError("This PDF is password-protected.")
        if not doc.authenticate(password):
            doc.close()
            raise EncryptedPDFError("Incorrect PDF password.", wrong_password=True)
    return doc


def extract_text(path: Path, password: str | None = None) -> str:
    """Extract embedded text from a PDF. Returns '' for scans and images.

    Raises EncryptedPDFError when a PDF is encrypted and either no password was
    supplied or the password did not unlock the file.
    """
    if path.suffix.lower() in IMAGE_SUFFIXES:
        return ""

    with vault.decrypted_temp_copy(path, auth.get_vault_key()) as plain_path:
        # Check encryption first with PyMuPDF so encrypted PDFs are never mistaken for blank scans.
        fitz_fallback_text: str | None = None
        try:
            doc = _open_fitz_unlocked(plain_path, password)
            try:
                if password is not None:
                    fitz_fallback_text = "\n".join(page.get_text("text") or "" for page in doc).strip()
            finally:
                doc.close()
        except ImportError:
            pass
        except EncryptedPDFError:
            raise
        except Exception as exc:
            log.debug("fitz pre-check skipped on %s: %s", path.name, exc)

        try:
            import pdfplumber
        except ImportError:
            if fitz_fallback_text is not None:
                return fitz_fallback_text
            log.error("pdfplumber not installed")
            return ""

        try:
            chunks: list[str] = []
            open_kwargs = {"password": password} if password is not None else {}
            with pdfplumber.open(plain_path, **open_kwargs) as pdf:
                for page in pdf.pages:
                    chunks.append(page.extract_text() or "")
            text = "\n".join(chunks).strip()
            if text or fitz_fallback_text is None:
                return text
            return fitz_fallback_text
        except Exception as exc:
            exc_name = type(exc).__name__.lower()
            exc_msg = str(exc).lower()
            if "password" in exc_name or "password" in exc_msg or "encrypted" in exc_msg:
                if password is not None:
                    raise EncryptedPDFError("Incorrect PDF password.", wrong_password=True) from exc
                raise EncryptedPDFError("This PDF is password-protected.") from exc
            if fitz_fallback_text is not None:
                return fitz_fallback_text
            log.warning("pdfplumber failed on %s: %s", path.name, exc)
            return ""


def needs_vision(text: str) -> bool:
    return len(text.strip()) < MIN_USABLE_CHARS


def render_pages(
    path: Path,
    max_pages: int = MAX_VISION_PAGES,
    password: str | None = None,
) -> list[bytes]:
    """Render pages to PNG bytes for the vision model."""
    if path.suffix.lower() in IMAGE_SUFFIXES:
        return [vault.read_file_bytes(path, auth.get_vault_key())]
    try:
        import fitz  # PyMuPDF
    except ImportError:
        log.error("pymupdf not installed; cannot render scanned pages")
        return []
    images: list[bytes] = []
    try:
        with vault.decrypted_temp_copy(path, auth.get_vault_key()) as plain_path:
            doc = _open_fitz_unlocked(plain_path, password)
            try:
                zoom = RASTER_DPI / 72
                matrix = fitz.Matrix(zoom, zoom)
                for page in doc[:max_pages]:
                    images.append(page.get_pixmap(matrix=matrix).tobytes("png"))
            finally:
                doc.close()
    except EncryptedPDFError:
        raise
    except Exception as exc:
        log.warning("page render failed on %s: %s", path.name, exc)
    return images
