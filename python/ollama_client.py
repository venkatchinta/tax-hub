"""Backward-compatible facade over the pluggable local LLM client (python/llm/).

All calls stay strictly on loopback (127.0.0.1 / localhost / [::1]).
"""
from __future__ import annotations

import llm

OLLAMA_HOST = llm.DEFAULT_OLLAMA_URL

MODEL_EXTRACT = llm.DEFAULT_OLLAMA_EXTRACT
MODEL_CLASSIFY = llm.DEFAULT_OLLAMA_CLASSIFY
MODEL_VISION = llm.DEFAULT_OLLAMA_VISION
MODEL_EMBED = llm.DEFAULT_OLLAMA_EMBED

REQUIRED_MODELS = [MODEL_EXTRACT, MODEL_CLASSIFY, MODEL_VISION]
OPTIONAL_MODELS = [MODEL_EMBED]

OllamaError = llm.LLMError


def active_model(role: str) -> str:
    """Return the configured/resolved model name for a role on the active local provider."""
    return llm.active_model_for(role)


def list_models() -> list[str]:
    return llm.list_models()


def health() -> dict:
    return llm.health()


def generate(
    model: str,
    prompt: str,
    system: str | None = None,
    fmt: str | dict | None = None,
    images: list[bytes] | None = None,
    timeout: float = 180.0,
    temperature: float = 0.0,
) -> str:
    return llm.generate(
        model=model,
        prompt=prompt,
        system=system,
        fmt=fmt,
        images=images,
        timeout=timeout,
        temperature=temperature,
    )


def embed(text: str, timeout: float = 30.0) -> list[float] | None:
    return llm.embed(text=text, timeout=timeout)


def parse_json_response(raw: str) -> dict:
    return llm.parse_json_response(raw)
