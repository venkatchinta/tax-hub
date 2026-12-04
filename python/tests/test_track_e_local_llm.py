"""Track E tests: pluggable local open-model backends (LM Studio, Ollama, OpenAI-compatible)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import llm
import ollama_client as ollama
from db import connection
from llm.config import LLMConfig, LoopbackViolationError, validate_local_base_url
from llm.providers import OpenAICompatibleProvider


@pytest.fixture(autouse=True)
def _restore_default_llm_config():
    prev = llm.get_config()
    yield
    llm.set_config(prev)


# ---- Strict loopback URL validation ------------------------------------

def test_loopback_url_validator_allows_local_and_blocks_remote():
    assert validate_local_base_url("http://127.0.0.1:1234/v1/") == "http://127.0.0.1:1234/v1"
    assert validate_local_base_url("http://localhost:11434") == "http://localhost:11434"
    assert validate_local_base_url("http://[::1]:8080/v1") == "http://[::1]:8080/v1"
    assert validate_local_base_url("https://127.0.0.1:8443/v1") == "https://127.0.0.1:8443/v1"

    blocked = [
        "",
        "https://api.openai.com/v1",
        "https://api.anthropic.com/v1",
        "http://192.168.1.42:1234/v1",
        "http://10.0.0.5:11434",
        "http://0.0.0.0:1234/v1",
        "http://127.0.0.1@evil.example/v1",
        "http://user:pass@127.0.0.1:1234/v1",
        "file:///etc/passwd",
        "http://127.0.0.1:1234/v1?redirect=https://evil.example",
    ]
    for url in blocked:
        with pytest.raises(LoopbackViolationError):
            validate_local_base_url(url)


# ---- SQLite settings persistence ---------------------------------------

def test_llm_config_persists_in_sqlite_settings(tmp_path):
    conn = connection.connect(tmp_path / "llm_settings.db")
    connection.migrate(conn)
    try:
        cfg = LLMConfig(
            provider="openai_compatible",
            preset="lmstudio",
            base_url="http://127.0.0.1:1234/v1",
            extract_model="qwen2.5-7b-instruct",
            classify_model="",
            vision_model="qwen2.5-vl-7b",
            embed_model="text-embedding-nomic-embed-text-v1.5",
            api_key="local-test-token",
        )
        llm.save_config_to_db(conn, cfg)
        assert cfg.to_dict(redact_api_key=True)["api_key"] == "••••••••"

        # Reset in-memory config, then reload from SQLite
        llm.set_config(LLMConfig())
        loaded = llm.load_config_from_db(conn)
        assert loaded.provider == "openai_compatible"
        assert loaded.preset == "lmstudio"
        assert loaded.base_url == "http://127.0.0.1:1234/v1"
        assert loaded.extract_model == "qwen2.5-7b-instruct"
        assert loaded.vision_model == "qwen2.5-vl-7b"
        assert loaded.embed_model == "text-embedding-nomic-embed-text-v1.5"
        assert loaded.api_key == "local-test-token"
    finally:
        conn.close()


# ---- LM Studio / OpenAI-compatible provider behavior -------------------

def test_lmstudio_provider_probe_generate_vision_fallback_and_embed(monkeypatch):
    seen_requests: list[tuple[str, str, dict | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        seen_requests.append((request.method, request.url.path, body))

        if request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "text-embedding-nomic-embed-text-v1.5"},
                        {"id": "qwen2.5-7b-instruct"},
                    ]
                },
            )
        if request.url.path == "/v1/chat/completions":
            # Simulate an LM Studio build rejecting response_format once, then succeeding.
            if "response_format" in (body or {}):
                return httpx.Response(400, json={"error": "response_format unsupported"})
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"role": "assistant", "content": '```json\n{"wages_box1": 125000.0}\n```'}}
                    ]
                },
            )
        if request.url.path == "/v1/embeddings":
            return httpx.Response(
                200,
                json={"data": [{"embedding": [0.1, 0.2, 0.3, 0.4]}]},
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    cfg = LLMConfig(
        provider="openai_compatible",
        preset="lmstudio",
        base_url="http://127.0.0.1:1234/v1",
        extract_model="",
        embed_model="text-embedding-nomic-embed-text-v1.5",
    )

    import inspect

    # Ensure both providers explicitly pass trust_env=False so system proxies never hijack localhost calls.
    src = inspect.getsource(OpenAICompatibleProvider._client)
    assert "trust_env=False" in src

    def patched_client(self, timeout: float) -> httpx.Client:
        return httpx.Client(base_url=self.config.base_url, transport=transport, timeout=timeout, trust_env=False)

    monkeypatch.setattr(OpenAICompatibleProvider, "_client", patched_client)
    llm.set_config(cfg)

    status = llm.health()
    assert status["reachable"] is True
    assert status["models_missing"] == []
    assert status["resolved_models"]["extract"] == "qwen2.5-7b-instruct"
    assert status["resolved_models"]["classify"] == "qwen2.5-7b-instruct"
    assert status["embed_model_present"] is True

    # Calling legacy ollama_client facade routes transparently to LM Studio's loaded model.
    raw = ollama.generate(
        ollama.MODEL_EXTRACT,
        "Extract W-2",
        system="JSON only",
        fmt={"type": "object", "properties": {"wages_box1": {"type": "number"}}},
    )
    assert ollama.parse_json_response(raw) == {"wages_box1": 125000.0}
    chat_calls = [req for req in seen_requests if req[1] == "/v1/chat/completions"]
    assert len(chat_calls) == 2  # initial json_schema + automatic fallback without response_format
    assert chat_calls[0][2]["model"] == "qwen2.5-7b-instruct"
    assert "response_format" in chat_calls[0][2]
    assert "response_format" not in chat_calls[1][2]

    # Vision request sends OpenAI multimodal image_url payload.
    ollama.generate(ollama.MODEL_VISION, "OCR this page", images=[b"\x89PNG\r\n"])
    vision_body = seen_requests[-1][2]
    user_msg = vision_body["messages"][-1]["content"]
    assert isinstance(user_msg, list)
    assert user_msg[1]["type"] == "image_url"
    assert user_msg[1]["image_url"]["url"].startswith("data:image/png;base64,")

    # Embedding request uses /v1/embeddings and returns vector.
    vec = ollama.embed("W-2 from Acme Corp")
    assert vec == [0.1, 0.2, 0.3, 0.4]


# ---- Dynamic embedding dimension storage -------------------------------

def test_dynamic_embed_dim_setting_and_reset(tmp_path):
    conn = connection.connect(tmp_path / "dims.db")
    connection.migrate(conn)
    try:
        assert connection.get_embed_dim(conn) == 768
        connection.reset_vector_space(conn, dim=384)
        assert connection.get_embed_dim(conn) == 384
    finally:
        conn.close()


# ---- FastAPI /settings/llm routes --------------------------------------

def test_settings_llm_api_endpoints_and_loopback_enforcement(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import server

    server.startup(tmp_path)
    monkeypatch.setattr(
        llm,
        "health",
        lambda cfg=None: {
            "provider": (cfg or llm.get_config()).provider,
            "preset": (cfg or llm.get_config()).preset,
            "label": "LM Studio",
            "base_url": (cfg or llm.get_config()).base_url,
            "reachable": True,
            "models_available": ["qwen2.5-7b-instruct"],
            "models_missing": [],
            "embed_model_present": False,
            "resolved_models": {
                "extract": "qwen2.5-7b-instruct",
                "classify": "qwen2.5-7b-instruct",
                "vision": "qwen2.5-7b-instruct",
                "embed": "",
            },
            "error": None,
        },
    )

    client = TestClient(server.app)

    # Remote cloud URLs are strictly rejected with HTTP 400.
    bad = client.post(
        "/settings/llm/test",
        json={"provider": "openai_compatible", "preset": "custom_local", "base_url": "https://api.openai.com/v1"},
    )
    assert bad.status_code == 400
    assert "loopback" in bad.json()["detail"].lower()

    bad_save = client.put(
        "/settings/llm",
        json={"provider": "openai_compatible", "preset": "custom_local", "base_url": "http://192.168.1.20:1234/v1"},
    )
    assert bad_save.status_code == 400

    # Saving LM Studio localhost config succeeds and updates /health.
    saved = client.put(
        "/settings/llm",
        json={
            "provider": "openai_compatible",
            "preset": "lmstudio",
            "base_url": "http://127.0.0.1:1234/v1",
            "extract_model": "qwen2.5-7b-instruct",
            "classify_model": "",
            "vision_model": "",
            "embed_model": "",
            "api_key": "lm-local-key",
        },
    )
    assert saved.status_code == 200
    assert saved.json()["config"]["preset"] == "lmstudio"
    assert saved.json()["config"]["api_key"] == "••••••••"

    got = client.get("/settings/llm")
    assert got.status_code == 200
    assert got.json()["config"]["base_url"] == "http://127.0.0.1:1234/v1"
    assert any(p["preset"] == "lmstudio" for p in got.json()["presets"])

    health_resp = client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["llm"]["preset"] == "lmstudio"
    assert health_resp.json()["status"] == "ok"
