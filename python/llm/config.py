"""LLM provider configuration: local loopback servers + opt-in Google Gemini & Anthropic Claude.

Local servers strictly enforce loopback-only endpoints (127.0.0.1, localhost, ::1).
Cloud providers are pinned exclusively to official HTTPS endpoints, require explicit
opt-in consent, default to pre-send PII redaction, and never store API keys in SQLite.
"""
from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import asdict, dataclass, field
from urllib.parse import urlparse

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_LMSTUDIO_URL = "http://127.0.0.1:1234/v1"
GOOGLE_GEMINI_URL = "https://generativelanguage.googleapis.com"
ANTHROPIC_URL = "https://api.anthropic.com"

DEFAULT_OLLAMA_EXTRACT = "qwen2.5:7b-instruct-q4_K_M"
DEFAULT_OLLAMA_CLASSIFY = "llama3.2:3b"
DEFAULT_OLLAMA_VISION = "qwen2-vl:7b"
DEFAULT_OLLAMA_EMBED = "nomic-embed-text"

DEFAULT_GEMINI_EXTRACT = "gemini-4-hydrogen"
DEFAULT_GEMINI_CLASSIFY = "gemini-3.5-flash-lite"
DEFAULT_GEMINI_VISION = "gemini-4-hydrogen"
DEFAULT_GEMINI_EMBED = "gemini-embedding-001"

DEFAULT_ANTHROPIC_EXTRACT = "claude-sonnet-4-6"
DEFAULT_ANTHROPIC_CLASSIFY = "claude-haiku-4-5"
DEFAULT_ANTHROPIC_VISION = "claude-sonnet-4-6"

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
LOCAL_PROVIDERS = {"ollama", "openai_compatible"}
CLOUD_PROVIDERS = {"google_gemini", "anthropic"}
VALID_PROVIDERS = LOCAL_PROVIDERS | CLOUD_PROVIDERS

CLOUD_FIXED_URLS = {
    "google_gemini": GOOGLE_GEMINI_URL,
    "anthropic": ANTHROPIC_URL,
}

PRESETS: dict[str, dict] = {
    "lmstudio": {
        "preset": "lmstudio",
        "label": "LM Studio",
        "provider": "openai_compatible",
        "is_cloud": False,
        "supports_vision": True,
        "supports_embed": True,
        "base_url": DEFAULT_LMSTUDIO_URL,
        "extract_model": "",
        "classify_model": "",
        "vision_model": "",
        "embed_model": "",
        "notes": "Local-only. LM Studio Local Server on port 1234 (/v1). Leave role models blank to use the active loaded model.",
    },
    "ollama": {
        "preset": "ollama",
        "label": "Ollama (native)",
        "provider": "ollama",
        "is_cloud": False,
        "supports_vision": True,
        "supports_embed": True,
        "base_url": DEFAULT_OLLAMA_URL,
        "extract_model": DEFAULT_OLLAMA_EXTRACT,
        "classify_model": DEFAULT_OLLAMA_CLASSIFY,
        "vision_model": DEFAULT_OLLAMA_VISION,
        "embed_model": DEFAULT_OLLAMA_EMBED,
        "notes": "Local-only. Native Ollama API on port 11434.",
    },
    "llamacpp": {
        "preset": "llamacpp",
        "label": "llama.cpp server",
        "provider": "openai_compatible",
        "is_cloud": False,
        "supports_vision": True,
        "supports_embed": True,
        "base_url": "http://127.0.0.1:8080/v1",
        "extract_model": "",
        "classify_model": "",
        "vision_model": "",
        "embed_model": "",
        "notes": "Local-only. llama-server OpenAI-compatible API on port 8080.",
    },
    "vllm": {
        "preset": "vllm",
        "label": "vLLM (local)",
        "provider": "openai_compatible",
        "is_cloud": False,
        "supports_vision": True,
        "supports_embed": True,
        "base_url": "http://127.0.0.1:8000/v1",
        "extract_model": "",
        "classify_model": "",
        "vision_model": "",
        "embed_model": "",
        "notes": "Local-only. vLLM OpenAI-compatible server on port 8000.",
    },
    "jan": {
        "preset": "jan",
        "label": "Jan (local)",
        "provider": "openai_compatible",
        "is_cloud": False,
        "supports_vision": True,
        "supports_embed": True,
        "base_url": "http://127.0.0.1:1337/v1",
        "extract_model": "",
        "classify_model": "",
        "vision_model": "",
        "embed_model": "",
        "notes": "Local-only. Jan Local API Server on port 1337.",
    },
    "custom_local": {
        "preset": "custom_local",
        "label": "Custom local (OpenAI-compatible)",
        "provider": "openai_compatible",
        "is_cloud": False,
        "supports_vision": True,
        "supports_embed": True,
        "base_url": DEFAULT_LMSTUDIO_URL,
        "extract_model": "",
        "classify_model": "",
        "vision_model": "",
        "embed_model": "",
        "notes": "Local-only. Any OpenAI-compatible server bound to 127.0.0.1 / localhost / [::1].",
    },
    "google_gemini": {
        "preset": "google_gemini",
        "label": "Google Gemini",
        "provider": "google_gemini",
        "is_cloud": True,
        "supports_vision": True,
        "supports_embed": True,
        "base_url": GOOGLE_GEMINI_URL,
        "extract_model": DEFAULT_GEMINI_EXTRACT,
        "classify_model": DEFAULT_GEMINI_CLASSIFY,
        "vision_model": DEFAULT_GEMINI_VISION,
        "embed_model": DEFAULT_GEMINI_EMBED,
        "notes": "Cloud opt-in. Uses official google-genai SDK with store=False (no server-side retention) and pre-send PII redaction.",
    },
    "anthropic": {
        "preset": "anthropic",
        "label": "Anthropic Claude",
        "provider": "anthropic",
        "is_cloud": True,
        "supports_vision": True,
        "supports_embed": False,
        "base_url": ANTHROPIC_URL,
        "extract_model": DEFAULT_ANTHROPIC_EXTRACT,
        "classify_model": DEFAULT_ANTHROPIC_CLASSIFY,
        "vision_model": DEFAULT_ANTHROPIC_VISION,
        "embed_model": "",
        "notes": "Cloud opt-in. Uses official Anthropic Messages API with pre-send PII redaction. Pair with hybrid local embeddings for semantic search.",
    },
}

SETTINGS_KEY = "llm_config"


class LoopbackViolationError(ValueError):
    """Raised when a non-loopback model endpoint URL is supplied for a local provider."""


def validate_local_base_url(raw_url: str) -> str:
    """Validate that raw_url strictly targets a loopback HTTP(S) endpoint."""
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
            "Local providers only connect to loopback servers "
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
    # Cloud opt-in & PII redaction settings
    cloud_consent_accepted: bool = False
    redact_pii_for_cloud: bool = True
    custom_redaction_terms: list[str] = field(default_factory=list)
    # Hybrid local routing (keep vision OCR and/or embeddings local while using cloud for text)
    hybrid_local_enabled: bool = False
    hybrid_local_vision: bool = True
    hybrid_local_embed: bool = True
    local_fallback_provider: str = "openai_compatible"
    local_fallback_preset: str = "lmstudio"
    local_fallback_base_url: str = DEFAULT_LMSTUDIO_URL
    local_fallback_vision_model: str = ""
    local_fallback_embed_model: str = ""

    def __post_init__(self) -> None:
        self.provider = (self.provider or "ollama").strip().lower()
        if self.provider not in VALID_PROVIDERS:
            raise ValueError(
                f"Unknown provider '{self.provider}'. Expected one of: {', '.join(sorted(VALID_PROVIDERS))}."
            )

        if self.provider in CLOUD_PROVIDERS:
            self.preset = self.provider
            # Pin cloud endpoints strictly to official HTTPS URLs (ignore arbitrary overrides).
            self.base_url = CLOUD_FIXED_URLS[self.provider]
        else:
            self.preset = (self.preset or ("ollama" if self.provider == "ollama" else "custom_local")).strip().lower()
            self.base_url = validate_local_base_url(self.base_url)

        if self.provider == "ollama":
            self.extract_model = (DEFAULT_OLLAMA_EXTRACT if self.extract_model is None else self.extract_model).strip()
            self.classify_model = (DEFAULT_OLLAMA_CLASSIFY if self.classify_model is None else self.classify_model).strip()
            self.vision_model = (DEFAULT_OLLAMA_VISION if self.vision_model is None else self.vision_model).strip()
            self.embed_model = (DEFAULT_OLLAMA_EMBED if self.embed_model is None else self.embed_model).strip()
        elif self.provider == "google_gemini":
            self.extract_model = (DEFAULT_GEMINI_EXTRACT if self.extract_model is None else self.extract_model).strip()
            self.classify_model = (DEFAULT_GEMINI_CLASSIFY if self.classify_model is None else self.classify_model).strip()
            self.vision_model = (DEFAULT_GEMINI_VISION if self.vision_model is None else self.vision_model).strip()
            self.embed_model = (DEFAULT_GEMINI_EMBED if self.embed_model is None else self.embed_model).strip()
        elif self.provider == "anthropic":
            self.extract_model = (DEFAULT_ANTHROPIC_EXTRACT if self.extract_model is None else self.extract_model).strip()
            self.classify_model = (DEFAULT_ANTHROPIC_CLASSIFY if self.classify_model is None else self.classify_model).strip()
            self.vision_model = (DEFAULT_ANTHROPIC_VISION if self.vision_model is None else self.vision_model).strip()
            self.embed_model = (self.embed_model or "").strip()
        else:
            self.extract_model = (self.extract_model or "").strip()
            self.classify_model = (self.classify_model or "").strip()
            self.vision_model = (self.vision_model or "").strip()
            self.embed_model = (self.embed_model or "").strip()

        self.api_key = (self.api_key or "").strip()
        self.cloud_consent_accepted = bool(self.cloud_consent_accepted)
        self.redact_pii_for_cloud = bool(self.redact_pii_for_cloud)
        self.custom_redaction_terms = [
            str(t).strip() for t in (self.custom_redaction_terms or []) if str(t).strip()
        ]

        # Validate hybrid local fallback settings (strictly loopback-only!).
        self.hybrid_local_enabled = bool(self.hybrid_local_enabled)
        self.hybrid_local_vision = bool(self.hybrid_local_vision)
        self.hybrid_local_embed = bool(self.hybrid_local_embed)
        self.local_fallback_provider = (self.local_fallback_provider or "openai_compatible").strip().lower()
        if self.local_fallback_provider not in LOCAL_PROVIDERS:
            raise ValueError(
                f"Hybrid local fallback must be a local provider ({', '.join(sorted(LOCAL_PROVIDERS))})."
            )
        self.local_fallback_preset = (self.local_fallback_preset or "lmstudio").strip().lower()
        self.local_fallback_base_url = validate_local_base_url(
            self.local_fallback_base_url or DEFAULT_LMSTUDIO_URL
        )
        self.local_fallback_vision_model = (self.local_fallback_vision_model or "").strip()
        self.local_fallback_embed_model = (self.local_fallback_embed_model or "").strip()

    @property
    def is_cloud(self) -> bool:
        return self.provider in CLOUD_PROVIDERS

    def local_fallback_config(self) -> LLMConfig:
        """Build a standalone local LLMConfig for hybrid vision/embed routing."""
        return LLMConfig(
            provider=self.local_fallback_provider,
            preset=self.local_fallback_preset,
            base_url=self.local_fallback_base_url,
            extract_model=self.local_fallback_vision_model,
            classify_model=self.local_fallback_vision_model,
            vision_model=self.local_fallback_vision_model,
            embed_model=self.local_fallback_embed_model,
        )

    def to_dict(self, redact_api_key: bool = False) -> dict:
        data = asdict(self)
        data["is_cloud"] = self.is_cloud
        if redact_api_key:
            data["api_key"] = "••••••••" if data.get("api_key") else ""
        return data

    @classmethod
    def from_dict(cls, data: dict) -> LLMConfig:
        preset_name = (data.get("preset") or "").strip().lower()
        base = dict(PRESETS.get(preset_name, {}))
        provider = data.get("provider", base.get("provider", "ollama"))
        return cls(
            provider=provider,
            preset=preset_name or base.get("preset", provider),
            base_url=data.get("base_url", base.get("base_url", DEFAULT_OLLAMA_URL)),
            extract_model=data.get("extract_model", base.get("extract_model")),
            classify_model=data.get("classify_model", base.get("classify_model")),
            vision_model=data.get("vision_model", base.get("vision_model")),
            embed_model=data.get("embed_model", base.get("embed_model")),
            api_key=data.get("api_key", ""),
            cloud_consent_accepted=data.get("cloud_consent_accepted", False),
            redact_pii_for_cloud=data.get("redact_pii_for_cloud", True),
            custom_redaction_terms=data.get("custom_redaction_terms", []),
            hybrid_local_enabled=data.get("hybrid_local_enabled", False),
            hybrid_local_vision=data.get("hybrid_local_vision", True),
            hybrid_local_embed=data.get("hybrid_local_embed", True),
            local_fallback_provider=data.get("local_fallback_provider", "openai_compatible"),
            local_fallback_preset=data.get("local_fallback_preset", "lmstudio"),
            local_fallback_base_url=data.get("local_fallback_base_url", DEFAULT_LMSTUDIO_URL),
            local_fallback_vision_model=data.get("local_fallback_vision_model", ""),
            local_fallback_embed_model=data.get("local_fallback_embed_model", ""),
        )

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
    payload = cfg.to_dict(redact_api_key=False)
    payload.pop("is_cloud", None)
    # Cloud API keys are NEVER persisted in SQLite — they live in OS keyring or env vars.
    if cfg.is_cloud:
        payload["api_key"] = ""
    conn.execute(
        "INSERT INTO settings(key, value, updated_at) VALUES (?, ?, datetime('now')) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = datetime('now')",
        (SETTINGS_KEY, json.dumps(payload)),
    )
    conn.commit()
