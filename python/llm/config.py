"""Local LLM provider configuration and strict loopback-only URL validation.

Tax Document Hub never sends documents or prompts off-machine. Every configured
endpoint must resolve to loopback (127.0.0.1, localhost, or ::1).
"""
from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import asdict, dataclass
from urllib.parse import urlparse

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_LMSTUDIO_URL = "http://127.0.0.1:1234/v1"

DEFAULT_OLLAMA_EXTRACT = "qwen2.5:7b-instruct-q4_K_M"
DEFAULT_OLLAMA_CLASSIFY = "llama3.2:3b"
DEFAULT_OLLAMA_VISION = "qwen2-vl:7b"
DEFAULT_OLLAMA_EMBED = "nomic-embed-text"

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
VALID_PROVIDERS = {"ollama", "openai_compatible"}

PRESETS: dict[str, dict] = {
    "ollama": {
        "preset": "ollama",
        "label": "Ollama (native)",
        "provider": "ollama",
        "base_url": DEFAULT_OLLAMA_URL,
        "extract_model": DEFAULT_OLLAMA_EXTRACT,
        "classify_model": DEFAULT_OLLAMA_CLASSIFY,
        "vision_model": DEFAULT_OLLAMA_VISION,
        "embed_model": DEFAULT_OLLAMA_EMBED,
        "notes": "Native Ollama API on port 11434.",
    },
    "lmstudio": {
        "preset": "lmstudio",
        "label": "LM Studio",
        "provider": "openai_compatible",
        "base_url": DEFAULT_LMSTUDIO_URL,
        "extract_model": "",
        "classify_model": "",
        "vision_model": "",
        "embed_model": "",
        "notes": "LM Studio Local Server on port 1234 (/v1). Leave role models blank to use the active loaded model.",
    },
    "llamacpp": {
        "preset": "llamacpp",
        "label": "llama.cpp server",
        "provider": "openai_compatible",
        "base_url": "http://127.0.0.1:8080/v1",
        "extract_model": "",
        "classify_model": "",
        "vision_model": "",
        "embed_model": "",
        "notes": "llama-server OpenAI-compatible API on port 8080.",
    },
    "vllm": {
        "preset": "vllm",
        "label": "vLLM (local)",
        "provider": "openai_compatible",
        "base_url": "http://127.0.0.1:8000/v1",
        "extract_model": "",
        "classify_model": "",
        "vision_model": "",
        "embed_model": "",
        "notes": "Local vLLM OpenAI-compatible server on port 8000.",
    },
    "jan": {
        "preset": "jan",
        "label": "Jan (local)",
        "provider": "openai_compatible",
        "base_url": "http://127.0.0.1:1337/v1",
        "extract_model": "",
        "classify_model": "",
        "vision_model": "",
        "embed_model": "",
        "notes": "Jan Local API Server on port 1337.",
    },
    "custom_local": {
        "preset": "custom_local",
        "label": "Custom local (OpenAI-compatible)",
        "provider": "openai_compatible",
        "base_url": DEFAULT_LMSTUDIO_URL,
        "extract_model": "",
        "classify_model": "",
        "vision_model": "",
        "embed_model": "",
        "notes": "Any OpenAI-compatible server bound to 127.0.0.1 / localhost / [::1].",
    },
}

SETTINGS_KEY = "llm_config"


class LoopbackViolationError(ValueError):
    """Raised when a non-loopback model endpoint URL is supplied."""


def validate_local_base_url(raw_url: str) -> str:
    """Validate that raw_url strictly targets a loopback HTTP(S) endpoint.

    Returns the normalized URL (without trailing slash). Raises
    LoopbackViolationError for any remote host, LAN IP, wildcard bind,
    non-HTTP scheme, or URL containing embedded credentials.
    """
    if not raw_url or not isinstance(raw_url, str):
        raise LoopbackViolationError("Model server URL is required and must be a localhost URL.")

    cleaned = raw_url.strip().rstrip("/")
    parsed = urlparse(cleaned)

    if parsed.scheme.lower() not in ("http", "https"):
        raise LoopbackViolationError(
            f"Unsupported URL scheme '{parsed.scheme or '(none)'}'. Use http://127.0.0.1:<port>."
        )
    if parsed.username or parsed.password:
        raise LoopbackViolationError("Model server URL must not contain credentials.")

    host = (parsed.hostname or "").strip().lower()
    if host not in LOOPBACK_HOSTS:
        raise LoopbackViolationError(
            f"Blocked non-local model host '{host or '(empty)'}'. "
            "Tax Document Hub only connects to local loopback servers "
            "(127.0.0.1, localhost, or [::1]) to keep tax data on this machine."
        )
    if parsed.query or parsed.fragment:
        raise LoopbackViolationError("Model server base URL must not contain query parameters or fragments.")

    return cleaned


@dataclass
class LLMConfig:
    provider: str = "ollama"
    preset: str = "ollama"
    base_url: str = DEFAULT_OLLAMA_URL
    extract_model: str | None = None
    classify_model: str | None = None
    vision_model: str | None = None
    embed_model: str | None = None
    api_key: str = ""

    def __post_init__(self) -> None:
        self.provider = (self.provider or "ollama").strip().lower()
        if self.provider not in VALID_PROVIDERS:
            raise ValueError(
                f"Unknown provider '{self.provider}'. Expected one of: {', '.join(sorted(VALID_PROVIDERS))}."
            )
        self.preset = (self.preset or ("ollama" if self.provider == "ollama" else "custom_local")).strip().lower()
        self.base_url = validate_local_base_url(self.base_url)

        if self.provider == "ollama":
            self.extract_model = (DEFAULT_OLLAMA_EXTRACT if self.extract_model is None else self.extract_model).strip()
            self.classify_model = (DEFAULT_OLLAMA_CLASSIFY if self.classify_model is None else self.classify_model).strip()
            self.vision_model = (DEFAULT_OLLAMA_VISION if self.vision_model is None else self.vision_model).strip()
            self.embed_model = (DEFAULT_OLLAMA_EMBED if self.embed_model is None else self.embed_model).strip()
        else:
            self.extract_model = (self.extract_model or "").strip()
            self.classify_model = (self.classify_model or "").strip()
            self.vision_model = (self.vision_model or "").strip()
            self.embed_model = (self.embed_model or "").strip()

        self.api_key = (self.api_key or "").strip()

    def to_dict(self, redact_api_key: bool = False) -> dict:
        data = asdict(self)
        if redact_api_key and data.get("api_key"):
            data["api_key"] = "••••••••"
        return data

    @classmethod
    def from_dict(cls, data: dict) -> LLMConfig:
        preset_name = (data.get("preset") or "").strip().lower()
        base = dict(PRESETS.get(preset_name, {}))
        merged = {
            "provider": data.get("provider", base.get("provider", "ollama")),
            "preset": preset_name or base.get("preset", "ollama"),
            "base_url": data.get("base_url", base.get("base_url", DEFAULT_OLLAMA_URL)),
            "extract_model": data.get("extract_model", base.get("extract_model", "")),
            "classify_model": data.get("classify_model", base.get("classify_model", "")),
            "vision_model": data.get("vision_model", base.get("vision_model", "")),
            "embed_model": data.get("embed_model", base.get("embed_model", "")),
            "api_key": data.get("api_key", ""),
        }
        return cls(**merged)

    @classmethod
    def from_env(cls) -> LLMConfig:
        preset = os.environ.get("TAXHUB_LLM_PRESET", "").strip().lower()
        base = dict(PRESETS.get(preset, PRESETS["ollama"]))
        provider = os.environ.get("TAXHUB_LLM_PROVIDER", base["provider"])
        base_url = os.environ.get("TAXHUB_LLM_BASE_URL", base["base_url"])
        return cls(
            provider=provider,
            preset=preset or base["preset"],
            base_url=base_url,
            extract_model=os.environ.get("TAXHUB_LLM_EXTRACT_MODEL", base["extract_model"]),
            classify_model=os.environ.get("TAXHUB_LLM_CLASSIFY_MODEL", base["classify_model"]),
            vision_model=os.environ.get("TAXHUB_LLM_VISION_MODEL", base["vision_model"]),
            embed_model=os.environ.get("TAXHUB_LLM_EMBED_MODEL", base["embed_model"]),
            api_key=os.environ.get("TAXHUB_LLM_API_KEY", ""),
        )


def load_from_db(conn: sqlite3.Connection) -> LLMConfig:
    """Load persisted LLM config from SQLite settings, falling back to env/defaults."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (SETTINGS_KEY,)).fetchone()
    if not row:
        return LLMConfig.from_env()
    try:
        payload = json.loads(row["value"])
        if isinstance(payload, dict):
            return LLMConfig.from_dict(payload)
    except Exception:
        pass
    return LLMConfig.from_env()


def save_to_db(conn: sqlite3.Connection, cfg: LLMConfig) -> None:
    conn.execute(
        "INSERT INTO settings(key, value, updated_at) VALUES (?, ?, datetime('now')) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = datetime('now')",
        (SETTINGS_KEY, json.dumps(cfg.to_dict(redact_api_key=False))),
    )
    conn.commit()
