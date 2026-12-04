"""Document classification and structured field extraction via local Ollama models."""
from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod
from pathlib import Path

from pydantic import BaseModel

import ollama_client as ollama
from extractors import pdf_text
from models.documents import DOC_TYPES, schema_for

log = logging.getLogger(__name__)

MAX_RAW_TEXT_STORED = 10_000
MAX_TEXT_TO_MODEL = 12_000

CLASSIFY_SYSTEM = (
    "You identify US tax documents. Reply with JSON only, no prose. "
    "Choose exactly one doc_type from the provided list. "
    "If the document does not clearly match any type, use \"unknown\"."
)

EXTRACT_SYSTEM = (
    "You extract structured data from US tax documents. Reply with JSON only. "
    "Use null for any field you cannot find in the text. Never guess a number. "
    "Return amounts as plain numbers without currency symbols or commas."
)

OCR_PROMPT = (
    "Transcribe all visible text from this tax document page. "
    "Preserve box numbers, labels, and amounts exactly as printed. "
    "Output the transcription only."
)


class ExtractionResult(BaseModel):
    doc_type: str
    fields: dict
    confidence: float
    model_used: str
    raw_text: str
    used_vision: bool = False
    error: str | None = None


class DocumentExtractor(ABC):
    @abstractmethod
    def classify(self, text: str) -> tuple[str, float]: ...

    @abstractmethod
    def extract(self, text: str, doc_type: str) -> ExtractionResult: ...


class OllamaExtractor(DocumentExtractor):
    def read_text(self, path: Path, password: str | None = None) -> tuple[str, bool]:
        """Return (text, used_vision). Falls back to the vision model for scans.

        Propagates EncryptedPDFError when a PDF is password-protected and cannot
        be unlocked with the supplied password.
        """
        text = pdf_text.extract_text(path, password=password)
        if not pdf_text.needs_vision(text):
            return text, False

        log.info("%s has no usable text layer; using vision model", path.name)
        images = pdf_text.render_pages(path, password=password)
        if not images:
            return text, False

        transcribed: list[str] = []
        vision_model = ollama.active_model("vision") or ollama.MODEL_VISION
        for image in images:
            try:
                transcribed.append(
                    ollama.generate(
                        vision_model, OCR_PROMPT, images=[image], timeout=300.0
                    )
                )
            except ollama.OllamaError as exc:
                log.warning("vision OCR failed: %s", exc)
        return "\n".join(transcribed).strip(), True

    def classify(self, text: str) -> tuple[str, float]:
        prompt = (
            f"Valid doc_type values: {', '.join(DOC_TYPES)}\n\n"
            f"Document text:\n---\n{text[:4000]}\n---\n\n"
            'Respond as: {"doc_type": "...", "confidence": 0.0, "payer_name": "..."}'
        )
        classify_model = ollama.active_model("classify") or ollama.MODEL_CLASSIFY
        try:
            raw = ollama.generate(
                classify_model, prompt, system=CLASSIFY_SYSTEM, fmt="json", timeout=60.0
            )
            data = ollama.parse_json_response(raw)
        except Exception as exc:
            log.warning("classification failed: %s", exc)
            return "unknown", 0.0

        doc_type = data.get("doc_type", "unknown")
        if doc_type not in DOC_TYPES:
            doc_type = "unknown"
        try:
            confidence = float(data.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < 0.5:
            doc_type = "unknown"
        return doc_type, confidence

    def extract(self, text: str, doc_type: str) -> ExtractionResult:
        model_cls = schema_for(doc_type)
        json_schema = model_cls.model_json_schema()
        extract_model = ollama.active_model("extract") or ollama.MODEL_EXTRACT
        prompt = (
            f"Document type: {doc_type}\n\n"
            f"Extract these fields:\n{json.dumps(json_schema.get('properties', {}), indent=2)}\n\n"
            f"Document text:\n---\n{text[:MAX_TEXT_TO_MODEL]}\n---"
        )

        for attempt, system in enumerate(
            [EXTRACT_SYSTEM, EXTRACT_SYSTEM + " Your previous reply was invalid JSON. Return valid JSON only."]
        ):
            try:
                raw = ollama.generate(
                    extract_model, prompt, system=system, fmt=json_schema, timeout=240.0
                )
                parsed = model_cls.model_validate(ollama.parse_json_response(raw))
                return ExtractionResult(
                    doc_type=doc_type,
                    fields=parsed.model_dump(),
                    confidence=_field_fill_ratio(parsed),
                    model_used=extract_model,
                    raw_text=text[:MAX_RAW_TEXT_STORED],
                )
            except Exception as exc:
                log.warning("extraction attempt %s failed: %s", attempt + 1, exc)
                last_error = str(exc)

        return ExtractionResult(
            doc_type=doc_type,
            fields={"_extraction_error": last_error},
            confidence=0.0,
            model_used=extract_model,
            raw_text=text[:MAX_RAW_TEXT_STORED],
            error=last_error,
        )


def _field_fill_ratio(parsed: BaseModel) -> float:
    """Confidence proxy: how much of the schema the model actually populated."""
    values = parsed.model_dump()
    if not values:
        return 0.0
    filled = sum(1 for v in values.values() if v not in (None, "", 0))
    return round(filled / len(values), 3)
