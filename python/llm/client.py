"""Unified runtime client for local open-model backends."""
from __future__ import annotations

import json
import sqlite3

from llm.config import (
    DEFAULT_OLLAMA_CLASSIFY,
    DEFAULT_OLLAMA_EMBED,
    DEFAULT_OLLAMA_EXTRACT,
    DEFAULT_OLLAMA_VISION,
    LLMConfig,
    PRESETS,
    load_from_db,
    save_to_db,
)
from llm.providers import BaseLocalProvider, LLMError, build_provider

_LEGACY_OLLAMA_ROLE = {
    DEFAULT_OLLAMA_EXTRACT: "extract",
    DEFAULT_OLLAMA_CLASSIFY: "classify",
    DEFAULT_OLLAMA_VISION: "vision",
    DEFAULT_OLLAMA_EMBED: "embed",
}

_active_config: LLMConfig = LLMConfig.from_env()


def get_config() -> LLMConfig:
    return _active_config


def set_config(cfg: LLMConfig) -> LLMConfig:
    global _active_config
    _active_config = cfg
    return _active_config


def load_config_from_db(conn: sqlite3.Connection) -> LLMConfig:
    return set_config(load_from_db(conn))


def save_config_to_db(conn: sqlite3.Connection, cfg: LLMConfig) -> LLMConfig:
    save_to_db(conn, cfg)
    return set_config(cfg)


def get_provider(cfg: LLMConfig | None = None) -> BaseLocalProvider:
    return build_provider(cfg or _active_config)


def _is_embed_name(name: str) -> bool:
    lowered = name.lower()
    return "embed" in lowered or "bge-" in lowered or "e5-" in lowered or "minilm" in lowered


def _model_present(wanted: str, available: list[str], provider: str) -> bool:
    if not wanted:
        return False
    if provider == "ollama":
        base = wanted.split(":")[0]
        return any(m == wanted or m.split(":")[0] == base for m in available)
    return wanted in available


def _pick_default_chat_model(available: list[str]) -> str:
    for m in available:
        if not _is_embed_name(m):
            return m
    return available[0] if available else ""


def active_model_for(role: str, cfg: LLMConfig | None = None, available: list[str] | None = None) -> str:
    """Resolve the model name to send for a given role ('extract', 'classify', 'vision', 'embed')."""
    c = cfg or _active_config
    if role == "embed":
        return c.embed_model

    if role == "extract":
        chosen = c.extract_model
    elif role == "classify":
        chosen = c.classify_model or c.extract_model
    elif role == "vision":
        chosen = c.vision_model or c.extract_model
    else:
        chosen = c.extract_model

    if chosen:
        return chosen
    if c.provider == "openai_compatible":
        models = available if available is not None else list_models(c)
        return _pick_default_chat_model(models)
    return ""


def list_models(cfg: LLMConfig | None = None) -> list[str]:
    _, models, _ = get_provider(cfg).probe()
    return models


def health(cfg: LLMConfig | None = None) -> dict:
    """Probe the configured local model server and summarize model readiness."""
    c = cfg or _active_config
    reachable, models, error = get_provider(c).probe()

    resolved = {
        "extract": active_model_for("extract", c, available=models),
        "classify": active_model_for("classify", c, available=models),
        "vision": active_model_for("vision", c, available=models),
        "embed": active_model_for("embed", c, available=models),
    }

    missing: list[str] = []
    if c.provider == "ollama":
        for role in ("extract", "classify", "vision"):
            wanted = resolved[role]
            if wanted and not _model_present(wanted, models, "ollama") and wanted not in missing:
                missing.append(wanted)
    else:
        # For LM Studio / llama.cpp / vLLM: check any explicitly configured model,
        # or flag if the server is up with zero models loaded.
        explicit = [m for m in (c.extract_model, c.classify_model, c.vision_model) if m]
        if explicit:
            for wanted in explicit:
                if not _model_present(wanted, models, c.provider) and wanted not in missing:
                    missing.append(wanted)
        elif reachable and not models:
            missing.append("(load a model in your local server)")

    embed_present = bool(
        resolved["embed"] and _model_present(resolved["embed"], models, c.provider)
    )

    preset_meta = PRESETS.get(c.preset, {})
    return {
        "provider": c.provider,
        "preset": c.preset,
        "label": preset_meta.get("label", c.preset),
        "base_url": c.base_url,
        "reachable": reachable,
        "models_available": models,
        "models_missing": missing,
        "embed_model_present": embed_present,
        "resolved_models": resolved,
        "error": error,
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
    """Generate text on the active local provider.

    If a caller passes a legacy Ollama default constant while another local
    provider (e.g. LM Studio) is active, it transparently maps to that role's
    configured model.
    """
    c = _active_config
    effective_model = model
    if c.provider != "ollama" and (not model or model in _LEGACY_OLLAMA_ROLE):
        role = _LEGACY_OLLAMA_ROLE.get(model, "extract")
        effective_model = active_model_for(role, c)
    if not effective_model:
        raise LLMError(
            f"No model configured or loaded on {c.base_url}. "
            "Load a model in your local server or select one in Model Settings."
        )
    return get_provider(c).generate(
        model=effective_model,
        prompt=prompt,
        system=system,
        fmt=fmt,
        images=images,
        timeout=timeout,
        temperature=temperature,
    )


def embed(text: str, timeout: float = 30.0) -> list[float] | None:
    c = _active_config
    model = active_model_for("embed", c)
    if not model:
        return None
    return get_provider(c).embed(model=model, text=text, timeout=timeout)


def parse_json_response(raw: str) -> dict:
    """Best-effort JSON parse of a model response."""
    raw = raw.strip()
    if raw.startswith("```"):
        parts = raw.split("```")
        if len(parts) >= 2:
            raw = parts[1]
            if raw.startswith("json"):
                raw = raw[4:]
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        raw = raw[start : end + 1]
    return json.loads(raw)
