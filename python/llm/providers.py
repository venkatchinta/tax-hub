"""LLM provider implementations: Ollama, OpenAI-compatible (LM Studio), Google Gemini, Anthropic Claude.

Local providers set trust_env=False so system HTTP_PROXY / HTTPS_PROXY env vars
cannot intercept loopback calls. Cloud providers use official SDK/HTTPS endpoints only.
"""
from __future__ import annotations

import base64
import logging
from abc import ABC, abstractmethod

import httpx

from llm import secrets
from llm.config import ANTHROPIC_URL, LLMConfig

log = logging.getLogger(__name__)

ANTHROPIC_API_VERSION = "2023-06-01"
ANTHROPIC_FALLBACK_MODELS = [
    "claude-sonnet-4-6",
    "claude-haiku-4-5",
    "claude-opus-4-6",
]
GEMINI_CURATED_MODELS = [
    "gemini-4-hydrogen",
    "gemini-4-argon",
    "gemini-4-neon",
    "gemini-3.5-flash-lite",
    "gemini-embedding-001",
    "gemini-embedding-2",
]


class LLMError(RuntimeError):
    """Raised when a model generation call fails."""


class BaseLocalProvider(ABC):
    def __init__(self, config: LLMConfig, api_key_override: str | None = None):
        self.config = config
        self._api_key_override = api_key_override

    def _resolve_api_key(self) -> str:
        if self._api_key_override:
            return self._api_key_override.strip()
        if self.config.api_key:
            return self.config.api_key
        stored, _ = secrets.get_api_key(self.config.provider)
        return stored

    def _client(self, timeout: float | httpx.Timeout) -> httpx.Client:
        headers: dict[str, str] = {}
        key = self._resolve_api_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return httpx.Client(
            base_url=self.config.base_url,
            timeout=timeout,
            headers=headers,
            trust_env=False,
        )

    @abstractmethod
    def probe(self) -> tuple[bool, list[str], str | None]:
        """Return (reachable, model_ids, error_message)."""

    @abstractmethod
    def generate(
        self,
        model: str,
        prompt: str,
        system: str | None = None,
        fmt: str | dict | None = None,
        images: list[bytes] | None = None,
        timeout: float = 180.0,
        temperature: float = 0.0,
    ) -> str: ...

    @abstractmethod
    def embed(self, model: str, text: str, timeout: float = 30.0) -> list[float] | None: ...


class OllamaProvider(BaseLocalProvider):
    """Native Ollama HTTP API (/api/tags, /api/generate, /api/embeddings)."""

    def probe(self) -> tuple[bool, list[str], str | None]:
        try:
            with self._client(httpx.Timeout(timeout=5.0, connect=0.75)) as c:
                resp = c.get("/api/tags")
                resp.raise_for_status()
                models = [m["name"] for m in resp.json().get("models", []) if m.get("name")]
                return True, models, None
        except Exception as exc:
            log.warning("could not reach Ollama at %s: %s", self.config.base_url, exc)
            return False, [], str(exc)

    def generate(
        self,
        model: str,
        prompt: str,
        system: str | None = None,
        fmt: str | dict | None = None,
        images: list[bytes] | None = None,
        timeout: float = 180.0,
        temperature: float = 0.0,
    ) -> str:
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
            with self._client(timeout) as c:
                resp = c.post("/api/generate", json=payload)
                resp.raise_for_status()
                return resp.json().get("response", "")
        except httpx.HTTPError as exc:
            raise LLMError(f"generation failed on {model}: {exc}") from exc

    def embed(self, model: str, text: str, timeout: float = 30.0) -> list[float] | None:
        if not model:
            return None
        try:
            with self._client(timeout) as c:
                resp = c.post("/api/embeddings", json={"model": model, "prompt": text})
                resp.raise_for_status()
                vec = resp.json().get("embedding")
                return vec if isinstance(vec, list) and vec else None
        except Exception as exc:
            log.warning("Ollama embedding failed: %s", exc)
            return None


class OpenAICompatibleProvider(BaseLocalProvider):
    """OpenAI-compatible local servers: LM Studio (:1234/v1), llama.cpp, vLLM, Jan."""

    def probe(self) -> tuple[bool, list[str], str | None]:
        try:
            with self._client(httpx.Timeout(timeout=5.0, connect=0.75)) as c:
                resp = c.get("/models")
                resp.raise_for_status()
                body = resp.json()
                raw = body.get("data", []) if isinstance(body, dict) else []
                models = [m["id"] for m in raw if isinstance(m, dict) and m.get("id")]
                return True, models, None
        except Exception as exc:
            log.warning("could not reach local OpenAI-compatible server at %s: %s", self.config.base_url, exc)
            return False, [], str(exc)

    def generate(
        self,
        model: str,
        prompt: str,
        system: str | None = None,
        fmt: str | dict | None = None,
        images: list[bytes] | None = None,
        timeout: float = 180.0,
        temperature: float = 0.0,
    ) -> str:
        messages: list[dict] = []
        if system:
            messages.append({"role": "system", "content": system})

        if images:
            content: list[dict] = [{"type": "text", "text": prompt}]
            for img in images:
                b64 = base64.b64encode(img).decode("ascii")
                content.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{b64}"},
                })
            messages.append({"role": "user", "content": content})
        else:
            messages.append({"role": "user", "content": prompt})

        payload: dict = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "stream": False,
        }
        if isinstance(fmt, dict):
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "tax_document_extraction",
                    "strict": False,
                    "schema": fmt,
                },
            }
        elif fmt == "json":
            payload["response_format"] = {"type": "json_object"}

        try:
            with self._client(timeout) as c:
                resp = c.post("/chat/completions", json=payload)
                if resp.status_code in (400, 422) and "response_format" in payload:
                    log.info("server rejected response_format on %s; retrying without it", model)
                    fallback = {k: v for k, v in payload.items() if k != "response_format"}
                    resp = c.post("/chat/completions", json=fallback)
                resp.raise_for_status()
                choices = resp.json().get("choices", [])
                if not choices:
                    return ""
                msg = choices[0].get("message", {})
                content_out = msg.get("content", "")
                if isinstance(content_out, list):
                    return "".join(
                        part.get("text", "") for part in content_out if isinstance(part, dict)
                    )
                return str(content_out or "")
        except httpx.HTTPError as exc:
            raise LLMError(f"generation failed on {model}: {exc}") from exc

    def embed(self, model: str, text: str, timeout: float = 30.0) -> list[float] | None:
        if not model:
            return None
        try:
            with self._client(timeout) as c:
                resp = c.post("/embeddings", json={"model": model, "input": text})
                resp.raise_for_status()
                data = resp.json().get("data", [])
                if data and isinstance(data[0], dict):
                    vec = data[0].get("embedding")
                    return vec if isinstance(vec, list) and vec else None
                return None
        except Exception as exc:
            log.warning("OpenAI-compatible embedding failed: %s", exc)
            return None


class GoogleGeminiProvider(BaseLocalProvider):
    """Official Google Gemini API via google-genai SDK (Interactions API with store=False)."""

    def _genai_client(self):
        api_key = self._resolve_api_key()
        if not api_key:
            raise LLMError(
                "No Google Gemini API key configured. Save a key in Settings (OS Keychain) "
                "or set GEMINI_API_KEY."
            )
        try:
            from google import genai  # noqa: PLC0415
        except ImportError as exc:
            raise LLMError(
                "google-genai SDK is not installed. Run: pip install -r python/requirements.txt"
            ) from exc
        return genai.Client(api_key=api_key)

    def probe(self) -> tuple[bool, list[str], str | None]:
        try:
            client = self._genai_client()
            discovered: list[str] = []
            for m in client.models.list():
                name = getattr(m, "name", None) or ""
                short = name.removeprefix("models/")
                if short and (
                    short.startswith("gemini-")
                    or short.startswith("gemma-")
                    or "embedding" in short
                ):
                    discovered.append(short)
            # Surface recommended current models first if present, plus any additional discovered models.
            ordered = [m for m in GEMINI_CURATED_MODELS if m in discovered]
            ordered += [m for m in discovered if m not in ordered]
            return True, ordered or list(GEMINI_CURATED_MODELS), None
        except Exception as exc:
            log.warning("Google Gemini probe failed: %s", exc)
            return False, [], str(exc)

    def generate(
        self,
        model: str,
        prompt: str,
        system: str | None = None,
        fmt: str | dict | None = None,
        images: list[bytes] | None = None,
        timeout: float = 180.0,
        temperature: float = 0.0,
    ) -> str:
        client = self._genai_client()
        if images:
            input_payload: str | list[dict] = [{"type": "text", "text": prompt}]
            for img in images:
                input_payload.append({
                    "type": "image",
                    "data": base64.b64encode(img).decode("ascii"),
                    "mime_type": "image/png",
                })
        else:
            input_payload = prompt

        kwargs: dict = {
            "model": model,
            "input": input_payload,
            "store": False,  # Never retain tax prompts/responses server-side
            "generation_config": {"temperature": temperature},
        }
        if system:
            kwargs["system_instruction"] = system
        if isinstance(fmt, dict):
            kwargs["response_format"] = {
                "type": "text",
                "mime_type": "application/json",
                "schema": fmt,
            }
        elif fmt == "json":
            kwargs["response_format"] = {
                "type": "text",
                "mime_type": "application/json",
            }

        try:
            interaction = client.interactions.create(**kwargs)
            return str(getattr(interaction, "output_text", "") or "")
        except Exception as exc:
            raise LLMError(f"Google Gemini generation failed on {model}: {exc}") from exc

    def embed(self, model: str, text: str, timeout: float = 30.0) -> list[float] | None:
        if not model:
            return None
        try:
            client = self._genai_client()
            response = client.models.embed_content(model=model, contents=text)
            embeddings = getattr(response, "embeddings", None) or []
            if embeddings:
                values = getattr(embeddings[0], "values", None)
                return list(values) if values else None
            return None
        except Exception as exc:
            log.warning("Google Gemini embedding failed: %s", exc)
            return None


class AnthropicProvider(BaseLocalProvider):
    """Official Anthropic Messages API (https://api.anthropic.com)."""

    def _anthropic_client(self, timeout: float) -> httpx.Client:
        api_key = self._resolve_api_key()
        if not api_key:
            raise LLMError(
                "No Anthropic API key configured. Save a key in Settings (OS Keychain) "
                "or set ANTHROPIC_API_KEY."
            )
        return httpx.Client(
            base_url=ANTHROPIC_URL,
            timeout=timeout,
            headers={
                "x-api-key": api_key,
                "anthropic-version": ANTHROPIC_API_VERSION,
                "content-type": "application/json",
            },
        )

    def probe(self) -> tuple[bool, list[str], str | None]:
        try:
            with self._anthropic_client(10.0) as c:
                resp = c.get("/v1/models")
                resp.raise_for_status()
                body = resp.json()
                raw = body.get("data", []) if isinstance(body, dict) else []
                models = [m["id"] for m in raw if isinstance(m, dict) and m.get("id")]
                return True, models or list(ANTHROPIC_FALLBACK_MODELS), None
        except Exception as exc:
            log.warning("Anthropic probe failed: %s", exc)
            return False, [], str(exc)

    def generate(
        self,
        model: str,
        prompt: str,
        system: str | None = None,
        fmt: str | dict | None = None,
        images: list[bytes] | None = None,
        timeout: float = 180.0,
        temperature: float = 0.0,
    ) -> str:
        effective_system = system or ""
        if fmt is not None:
            json_hint = "Return valid JSON only with no markdown fences or extra commentary."
            effective_system = f"{effective_system}\n{json_hint}".strip()

        if images:
            content: str | list[dict] = []
            for img in images:
                content.append({
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/png",
                        "data": base64.b64encode(img).decode("ascii"),
                    },
                })
            content.append({"type": "text", "text": prompt})
        else:
            content = prompt

        payload: dict = {
            "model": model,
            "max_tokens": 4096,
            "temperature": temperature,
            "messages": [{"role": "user", "content": content}],
        }
        if effective_system:
            payload["system"] = effective_system

        try:
            with self._anthropic_client(timeout) as c:
                resp = c.post("/v1/messages", json=payload)
                resp.raise_for_status()
                blocks = resp.json().get("content", [])
                return "".join(
                    b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"
                )
        except httpx.HTTPError as exc:
            raise LLMError(f"Anthropic generation failed on {model}: {exc}") from exc

    def embed(self, model: str, text: str, timeout: float = 30.0) -> list[float] | None:
        # Anthropic does not provide a native embeddings endpoint; pair with hybrid local embeddings.
        return None


def build_provider(config: LLMConfig, api_key_override: str | None = None) -> BaseLocalProvider:
    if config.provider == "ollama":
        return OllamaProvider(config, api_key_override=api_key_override)
    if config.provider == "google_gemini":
        return GoogleGeminiProvider(config, api_key_override=api_key_override)
    if config.provider == "anthropic":
        return AnthropicProvider(config, api_key_override=api_key_override)
    return OpenAICompatibleProvider(config, api_key_override=api_key_override)
