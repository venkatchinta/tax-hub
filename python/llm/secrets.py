"""OS-native API key storage via keyring + environment variable fallback.

API keys are NEVER written in plain text to SQLite (app.db), logs, or exports.
"""
from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)

SERVICE_NAME = "tax-document-hub"

ENV_VARS: dict[str, tuple[str, ...]] = {
    "google_gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "openai_compatible": ("TAXHUB_LLM_API_KEY",),
    "ollama": (),
}


class KeyringUnavailableError(RuntimeError):
    """Raised when the OS credential store is unavailable to persist an API key."""


def _load_keyring():
    try:
        import keyring  # noqa: PLC0415
        from keyring.backends import fail  # noqa: PLC0415

        backend = keyring.get_keyring()
        if isinstance(backend, fail.Keyring):
            return None
        return keyring
    except Exception:
        return None


def keyring_available() -> bool:
    return _load_keyring() is not None


def get_api_key(provider: str) -> tuple[str, str]:
    """Return (secret_value, source) where source is 'keyring', 'env', or 'none'."""
    prov = (provider or "").strip().lower()
    kr = _load_keyring()
    if kr is not None:
        try:
            stored = kr.get_password(SERVICE_NAME, prov)
            if stored:
                return stored.strip(), "keyring"
        except Exception as exc:
            log.warning("could not read keyring entry for %s: %s", prov, exc)

    for env_name in ENV_VARS.get(prov, ()):
        val = (os.environ.get(env_name) or "").strip()
        if val:
            return val, "env"

    return "", "none"


def set_api_key(provider: str, value: str) -> None:
    """Persist an API key in the OS credential store (Windows Credential Manager / Keychain / Secret Service)."""
    prov = (provider or "").strip().lower()
    cleaned = (value or "").strip()
    if not cleaned:
        delete_api_key(prov)
        return
    kr = _load_keyring()
    if kr is None:
        env_hint = ENV_VARS.get(prov, ("API_KEY",))[0] if ENV_VARS.get(prov) else "API_KEY"
        raise KeyringUnavailableError(
            "OS credential store (keyring) is not available on this system. "
            f"Set the {env_hint} environment variable instead — Tax Document Hub does not store "
            "cloud API keys in plain text inside app.db."
        )
    try:
        kr.set_password(SERVICE_NAME, prov, cleaned)
    except Exception as exc:
        raise KeyringUnavailableError(f"Could not store API key in OS keychain: {exc}") from exc


def delete_api_key(provider: str) -> None:
    prov = (provider or "").strip().lower()
    kr = _load_keyring()
    if kr is None:
        return
    try:
        kr.delete_password(SERVICE_NAME, prov)
    except Exception:
        pass


def key_status(provider: str) -> dict:
    prov = (provider or "").strip().lower()
    _, source = get_api_key(prov)
    env_names = ENV_VARS.get(prov, ())
    return {
        "configured": source != "none",
        "source": source,
        "env_var": env_names[0] if env_names else None,
        "keyring_available": keyring_available(),
    }
