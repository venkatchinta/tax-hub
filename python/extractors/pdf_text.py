"""PDF text extraction. Falls back to page rasterization for scanned documents."""
from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger(__name__)

MIN_USABLE_CHARS = 50
RASTER_DPI = 200
MAX_VISION_PAGES = 6
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"}


def extract_text(path: Path) -> str:
    """Extract embedded text from a PDF. Returns '' for scans and images."""
    if path.suffix.lower() in IMAGE_SUFFIXES:
        return ""
    try:
        import pdfplumber
    except ImportError:
        log.error("pdfplumber not installed")
        return ""
    try:
        chunks: list[str] = []
        with pdfplumber.open(path) as pdf:
            for page in pdf.pages:
                chunks.append(page.extract_text() or "")
        return "\n".join(chunks).strip()
    except Exception as exc:
        log.warning("pdfplumber failed on %s: %s", path.name, exc)
        return ""


def needs_vision(text: str) -> bool:
    return len(text.strip()) < MIN_USABLE_CHARS


def render_pages(path: Path, max_pages: int = MAX_VISION_PAGES) -> list[bytes]:
    """Render pages to PNG bytes for the vision model."""
    if path.suffix.lower() in IMAGE_SUFFIXES:
        return [path.read_bytes()]
    try:
        import fitz  # PyMuPDF
    except ImportError:
        log.error("pymupdf not installed; cannot render scanned pages")
        return []
    images: list[bytes] = []
    try:
        with fitz.open(path) as doc:
            zoom = RASTER_DPI / 72
            matrix = fitz.Matrix(zoom, zoom)
            for page in doc[:max_pages]:
                images.append(page.get_pixmap(matrix=matrix).tobytes("png"))
    except Exception as exc:
        log.warning("page render failed on %s: %s", path.name, exc)
    return images
