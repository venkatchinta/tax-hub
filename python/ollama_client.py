"""Thin client for the local Ollama server. All calls stay on 127.0.0.1."""
from __future__ import annotations

import base64
import json
import logging

import httpx

log = logging.getLogger(__name__)

OLLAMA_HOST = "http://127.0.0.1:11434"

MODEL_EXTRACT = "qwen2.5:7b-instruct-q4_K_M"
MODEL_CLASSIFY = "llama3.2:3b"
MODEL_VISION = "qwen2-vl:7b"
MODEL_EMBED = "nomic-embed-text"

REQUIRED_MODELS = [MODEL_EXTRACT, MODEL_CLASSIFY, MODEL_VISION]
OPTIONAL_MODELS = [MODEL_EMBED]


class OllamaError(RuntimeError):
    pass


def _client(timeout: float) -> httpx.Client:
    return httpx.Client(base_url=OLLAMA_HOST, timeout=timeout)


def list_models() -> list[str]:
    """Return installed model tags. Empty list when Ollama is unreachable."""
    try:
        with _client(5.0) as c:
            resp = c.get("/api/tags")
            resp.raise_for_status()
            return [m["name"] for m in resp.json().get("models", [])]
    except Exception as exc:
        log.warning("could not reach Ollama: %s", exc)
        return []


def health() -> dict:
    models = list_models()

    def present(name: str) -> bool:
        base = name.split(":")[0]
        return any(m == name or m.split(":")[0] == base for m in models)

    missing = [m for m in REQUIRED_MODELS if not present(m)]
    return {
        "reachable": bool(models),
        "models_available": models,
        "models_missing": missing,
        "embed_model_present": present(MODEL_EMBED),
    }


def generate(
    model: str,
    prompt: str,
    system: str | None = None,
    fmt: str | dict | None = None,
    images: list[bytes] | None = None,
    timeout: float = 180.0,
    temperature: float = 0.0,
) -> str:
    """Single-shot generation. `fmt` may be "json" or a JSON schema dict."""
    payload: dict = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": temperature},
    }
    if system:
        payload["system"] = system
    if fmt is not None:
        payload["format"] = fmt
    if images:
        payload["images"] = [base64.b64encode(i).decode("ascii") for i in images]

    try:
        with _client(timeout) as c:
            resp = c.post("/api/generate", json=payload)
            resp.raise_for_status()
            return resp.json().get("response", "")
    except httpx.HTTPError as exc:
        raise OllamaError(f"generation failed on {model}: {exc}") from exc


def embed(text: str, timeout: float = 30.0) -> list[float] | None:
    """Return an embedding vector, or None on any failure."""
    try:
        with _client(timeout) as c:
            resp = c.post("/api/embeddings", json={"model": MODEL_EMBED, "prompt": text})
            resp.raise_for_status()
            vec = resp.json().get("embedding")
            return vec if isinstance(vec, list) and vec else None
    except Exception as exc:
        log.warning("embedding failed: %s", exc)
        return None


def parse_json_response(raw: str) -> dict:
    """Best-effort JSON parse of a model response."""
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        raw = raw[start : end + 1]
    return json.loads(raw)
