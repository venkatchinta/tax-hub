"""Unified runtime client for local, cloud, and hybrid LLM backends."""
from __future__ import annotations

import json
import logging
import sqlite3

from llm import redaction, secrets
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

log = logging.getLogger(__name__)

_LEGACY_OLLAMA_ROLE = {
    DEFAULT_OLLAMA_EXTRACT: "extract",
    DEFAULT_OLLAMA_CLASSIFY: "classify",
    DEFAULT_OLLAMA_VISION: "vision",
    DEFAULT_OLLAMA_EMBED: "embed",
}

MODEL_USAGE_STEPS = [
    {
        "step": "Scanned PDF & receipt OCR",
        "role": "vision",
        "description": "Triggered only when a PDF has no selectable text layer (< 50 chars). Renders pages and transcribes visible boxes and amounts.",
        "offline_behavior": "Saves document for manual review.",
    },
    {
        "step": "Document classification",
        "role": "classify",
        "description": "Identifies one of 23 supported US tax form types (W-2, 1099s, K-1, 1040, etc.) with a confidence score.",
        "offline_behavior": "Marks as 'unknown' so you pick the form type.",
    },
    {
        "step": "Structured field extraction",
        "role": "extract",
        "description": "Populates the form's structured schema fields for your side-by-side verification (nothing counts until you confirm).",
        "offline_behavior": "Opens empty review fields for manual entry.",
    },
    {
        "step": "Rental expense categorization (Tier 3)",
        "role": "classify",
        "description": "Suggests Schedule E buckets for bank/card rows not already matched by your standing rules or verified similarity.",
        "offline_behavior": "Marks rows 'Needs review' for manual assignment.",
    },
    {
        "step": "Semantic search & duplicate scan detection (optional)",
        "role": "embed",
        "description": "Generates vector embeddings for meaning-based search, re-scan duplicate alerts, and Tier-2 expense similarity.",
        "offline_behavior": "Falls back cleanly to SQL text search and exact SHA-256 hash dedupe.",
    },
]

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


def get_provider(cfg: LLMConfig | None = None, api_key_override: str | None = None) -> BaseLocalProvider:
    return build_provider(cfg or _active_config, api_key_override=api_key_override)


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


def _uses_local_hybrid(role: str, cfg: LLMConfig) -> bool:
    if not (cfg.is_cloud and cfg.hybrid_local_enabled):
        return False
    if role == "vision" and cfg.hybrid_local_vision:
        return True
    if role == "embed" and cfg.hybrid_local_embed:
        return True
    return False


def _config_for_role(role: str, cfg: LLMConfig) -> LLMConfig:
    return cfg.local_fallback_config() if _uses_local_hybrid(role, cfg) else cfg


def active_model_for(role: str, cfg: LLMConfig | None = None, available: list[str] | None = None) -> str:
    """Resolve the effective model name for a role ('extract', 'classify', 'vision', 'embed')."""
    base_cfg = cfg or _active_config
    c = _config_for_role(role, base_cfg)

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


def list_models(cfg: LLMConfig | None = None, api_key_override: str | None = None) -> list[str]:
    _, models, _ = get_provider(cfg, api_key_override=api_key_override).probe()
    return models


def health(cfg: LLMConfig | None = None, api_key_override: str | None = None) -> dict:
    """Probe the configured primary model server (and hybrid local server if enabled)."""
    c = cfg or _active_config
    reachable, models, error = get_provider(c, api_key_override=api_key_override).probe()

    local_status = None
    local_models: list[str] = []
    if c.is_cloud and c.hybrid_local_enabled:
        local_cfg = c.local_fallback_config()
        loc_ok, local_models, loc_err = get_provider(local_cfg).probe()
        local_status = {
            "provider": local_cfg.provider,
            "preset": local_cfg.preset,
            "label": PRESETS.get(local_cfg.preset, {}).get("label", local_cfg.preset),
            "base_url": local_cfg.base_url,
            "reachable": loc_ok,
            "models_available": local_models,
            "error": loc_err,
        }

    resolved = {
        "extract": active_model_for("extract", c, available=models),
        "classify": active_model_for("classify", c, available=models),
        "vision": active_model_for(
            "vision", c, available=local_models if _uses_local_hybrid("vision", c) else models
        ),
        "embed": active_model_for(
            "embed", c, available=local_models if _uses_local_hybrid("embed", c) else models
        ),
    }

    missing: list[str] = []
    if c.provider == "ollama":
        for role in ("extract", "classify", "vision"):
            wanted = resolved[role]
            if wanted and not _model_present(wanted, models, "ollama") and wanted not in missing:
                missing.append(wanted)
    elif c.provider == "openai_compatible":
        explicit = [m for m in (c.extract_model, c.classify_model, c.vision_model) if m]
        if explicit:
            for wanted in explicit:
                if not _model_present(wanted, models, c.provider) and wanted not in missing:
                    missing.append(wanted)
        elif reachable and not models:
            missing.append("(load a model in your local server)")
    else:
        # Cloud provider: ensure required text model is configured
        if not resolved["extract"]:
            missing.append("(select an extraction model)")

    embed_cfg = _config_for_role("embed", c)
    embed_pool = local_models if _uses_local_hybrid("embed", c) else models
    embed_present = bool(
        resolved["embed"]
        and (
            _model_present(resolved["embed"], embed_pool, embed_cfg.provider)
            or (embed_cfg.is_cloud and reachable and bool(resolved["embed"]))
        )
    )

    roles_routing = {}
    for role in ("extract", "classify", "vision", "embed"):
        role_cfg = _config_for_role(role, c)
        roles_routing[role] = {
            "provider": role_cfg.provider,
            "label": PRESETS.get(role_cfg.preset, {}).get("label", role_cfg.preset),
            "is_cloud": role_cfg.is_cloud,
            "model": resolved[role],
        }

    preset_meta = PRESETS.get(c.preset, {})
    return {
        "provider": c.provider,
        "preset": c.preset,
        "label": preset_meta.get("label", c.preset),
        "is_cloud": c.is_cloud,
        "base_url": c.base_url,
        "reachable": reachable,
        "models_available": models,
        "models_missing": missing,
        "embed_model_present": embed_present,
        "resolved_models": resolved,
        "hybrid_local_enabled": bool(c.is_cloud and c.hybrid_local_enabled),
        "local_status": local_status,
        "roles_routing": roles_routing,
        "api_key_status": secrets.key_status(c.provider),
        "error": error,
    }


def _infer_role(model: str, images: list[bytes] | None, cfg: LLMConfig) -> str:
    if images:
        return "vision"
    if model in _LEGACY_OLLAMA_ROLE:
        return _LEGACY_OLLAMA_ROLE[model]
    if model and model == cfg.classify_model and model != cfg.extract_model:
        return "classify"
    if model and model == cfg.vision_model and model != cfg.extract_model:
        return "vision"
    return "extract"


def generate(
    model: str,
    prompt: str,
    system: str | None = None,
    fmt: str | dict | None = None,
    images: list[bytes] | None = None,
    timeout: float = 180.0,
    temperature: float = 0.0,
) -> str:
    """Generate text on the active local, cloud, or hybrid provider."""
    base_cfg = _active_config
    role = _infer_role(model, images, base_cfg)
    target_cfg = _config_for_role(role, base_cfg)

    if target_cfg.is_cloud and not base_cfg.cloud_consent_accepted:
        raise LLMError(
            "Cloud model provider is selected without explicit opt-in consent. "
            "Open Settings and confirm cloud processing before running extraction."
        )

    effective_model = model
    if target_cfg.provider != "ollama" and (
        not model or model in _LEGACY_OLLAMA_ROLE or _uses_local_hybrid(role, base_cfg)
    ):
        effective_model = active_model_for(role, base_cfg)
    elif _uses_local_hybrid(role, base_cfg):
        effective_model = active_model_for(role, base_cfg)

    if not effective_model:
        raise LLMError(
            f"No model configured or loaded on {target_cfg.base_url}. "
            "Load a model in your local server or select one in Settings."
        )

    outbound_prompt = prompt
    if target_cfg.is_cloud and base_cfg.redact_pii_for_cloud:
        outbound_prompt, redacted_count = redaction.redact_text(
            prompt, base_cfg.custom_redaction_terms
        )
        if redacted_count:
            log.info("redacted %s PII pattern(s) before %s request", redacted_count, target_cfg.provider)

    return get_provider(target_cfg).generate(
        model=effective_model,
        prompt=outbound_prompt,
        system=system,
        fmt=fmt,
        images=images,
        timeout=timeout,
        temperature=temperature,
    )


def embed(text: str, timeout: float = 30.0) -> list[float] | None:
    base_cfg = _active_config
    target_cfg = _config_for_role("embed", base_cfg)
    model = active_model_for("embed", base_cfg)
    if not model:
        return None
    if target_cfg.is_cloud and not base_cfg.cloud_consent_accepted:
        return None
    outbound = text
    if target_cfg.is_cloud and base_cfg.redact_pii_for_cloud:
        outbound, _ = redaction.redact_text(text, base_cfg.custom_redaction_terms)
    return get_provider(target_cfg).embed(model=model, text=outbound, timeout=timeout)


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
