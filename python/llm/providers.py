"""Local LLM provider implementations (native Ollama + OpenAI-compatible).

Every httpx.Client sets trust_env=False so system HTTP_PROXY / HTTPS_PROXY
environment variables cannot intercept or route loopback requests off-machine.
"""
from __future__ import annotations

import base64
import logging
from abc import ABC, abstractmethod

import httpx

from llm.config import LLMConfig

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """Raised when a local model generation call fails."""


class BaseLocalProvider(ABC):
    def __init__(self, config: LLMConfig):
        self.config = config

    def _client(self, timeout: float) -> httpx.Client:
        headers: dict[str, str] = {}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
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
            with self._client(5.0) as c:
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
            with self._client(5.0) as c:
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
                # Some LM Studio / llama.cpp models reject response_format with 400/422;
                # retry once without response_format so JSON extraction still succeeds.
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


def build_provider(config: LLMConfig) -> BaseLocalProvider:
    if config.provider == "ollama":
        return OllamaProvider(config)
    return OpenAICompatibleProvider(config)
