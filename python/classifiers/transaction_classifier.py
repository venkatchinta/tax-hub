"""Schedule E categorization via the local classification model.

Transactions are batched 20 at a time to keep round trips down. Confidence
thresholds come straight from the milestone spec: at or above 0.85 the category
is applied and review is cleared; between 0.50 and 0.85 it is applied but still
flagged; below 0.50 it becomes unclear_needs_review.
"""
from __future__ import annotations

import logging

import ollama_client as ollama
from models import schedule_e

log = logging.getLogger(__name__)

BATCH_SIZE = 20

SYSTEM = (
    "You categorize rental property expense transactions for US Schedule E. "
    "Reply with JSON only, no prose. Never invent a category code that is not "
    "in the provided list."
)


def _prompt(batch: list[dict]) -> str:
    lines = []
    for i, txn in enumerate(batch):
        vendor = txn.get("vendor") or txn.get("description") or ""
        lines.append(
            f'{i}. vendor: "{vendor}" | description: "{txn.get("description", "")}" '
            f'| amount: ${txn.get("amount", 0):.2f}'
        )

    return (
        "Categories (pick exactly one code per transaction):\n"
        f"{schedule_e.prompt_block()}\n\n"
        f"{schedule_e.CRITICAL_DISTINCTIONS}\n\n"
        "Transactions:\n"
        + "\n".join(lines)
        + "\n\nReturn JSON of this exact shape, one entry per transaction index:\n"
        '{"results": [{"index": 0, "category": "repairs", "confidence": 0.9, '
        '"sub_label": null}]}\n'
        "Use sub_label only when category is \"other\"."
    )


def _apply_thresholds(category: str, confidence: float) -> tuple[str, float, int]:
    """Return (category, confidence, needs_review) per the spec's thresholds."""
    if not schedule_e.is_valid(category) or category in schedule_e.NOT_AUTO_ASSIGNABLE:
        return "unclear_needs_review", confidence, 1
    if confidence < schedule_e.NEEDS_REVIEW:
        return "unclear_needs_review", confidence, 1
    if confidence < schedule_e.AUTO_APPLY:
        return category, confidence, 1
    return category, confidence, 0


def classify_batch(transactions: list[dict]) -> list[dict]:
    """Classify a list of transactions. Always returns one result per input.

    A model failure yields unclear_needs_review rather than an exception — an
    unclassified transaction is a review item, not a broken import.
    """
    results: list[dict] = []

    for start in range(0, len(transactions), BATCH_SIZE):
        batch = transactions[start : start + BATCH_SIZE]
        parsed: dict[int, dict] = {}

        try:
            classify_model = ollama.active_model("classify") or ollama.MODEL_CLASSIFY
            raw = ollama.generate(
                classify_model,
                _prompt(batch),
                system=SYSTEM,
                fmt="json",
                timeout=180.0,
            )
            data = ollama.parse_json_response(raw)
            for entry in data.get("results", []):
                try:
                    parsed[int(entry["index"])] = entry
                except (KeyError, TypeError, ValueError):
                    continue
        except Exception as exc:
            log.warning("batch classification failed at offset %s: %s", start, exc)

        for i, txn in enumerate(batch):
            entry = parsed.get(i, {})
            category = entry.get("category", "unclear_needs_review")
            try:
                confidence = float(entry.get("confidence", 0.0))
            except (TypeError, ValueError):
                confidence = 0.0

            category, confidence, needs_review = _apply_thresholds(category, confidence)
            sub_label = entry.get("sub_label") if category == "other" else None

            results.append({
                "id": txn.get("id"),
                "category": category,
                "sub_label": sub_label,
                "confidence": round(confidence, 3),
                "needs_review": needs_review,
                "suggestion_source": "llm",
            })

    return results


def unclassified(transaction_id: int | None = None) -> dict:
    """The fallback result when no classification path produced anything."""
    return {
        "id": transaction_id,
        "category": "unclear_needs_review",
        "sub_label": None,
        "confidence": 0.0,
        "needs_review": 1,
        "suggestion_source": None,
    }
