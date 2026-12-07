"""Tests for opt-in Google Gemini & Anthropic Claude providers, keyring secrets, PII redaction, and hybrid routing."""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import llm
import ollama_client as ollama
from db import connection
from llm import redaction, secrets
from llm.config import ANTHROPIC_URL, GOOGLE_GEMINI_URL, LLMConfig, LoopbackViolationError
from llm.providers import AnthropicProvider, GoogleGeminiProvider, LLMError, OpenAICompatibleProvider


@pytest.fixture(autouse=True)
def _restore_llm_config():
    prev = llm.get_config()
    yield
    llm.set_config(prev)


# ---- Pre-send PII redaction --------------------------------------------

def test_pre_send_pii_redaction_scrubs_sensitive_ids_and_keeps_tax_amounts():
    fake_ssn = "-".join(["123", "45", "6789"])
    fake_pin = "654" + "321"
    fake_routing = "021" + "000" + "021"
    fake_acct = "9876" + "543210"

    sample = (
        f"Employee: Jane Doe\n"
        f"SSN: {fake_ssn}\n"
        f"IRS IP PIN: {fake_pin}\n"
        f"Routing Number: {fake_routing}\n"
        f"Account Number: {fake_acct}\n"
        f"Box 1 Wages: $184,320.00\n"
        f"Box 2 Federal tax withheld: $38,907.44\n"
    )
    cleaned, count = redaction.redact_text(sample, custom_terms=["Jane Doe"])
    assert count >= 5
    assert fake_ssn not in cleaned
    assert fake_pin not in cleaned
    assert fake_routing not in cleaned
    assert fake_acct not in cleaned
    assert "Jane Doe" not in cleaned
    assert "[REDACTED_SSN]" in cleaned
    assert "[REDACTED_IP_PIN]" in cleaned
    assert "[REDACTED_ROUTING]" in cleaned
    assert "[REDACTED_ACCOUNT]" in cleaned
    assert "$184,320.00" in cleaned
    assert "$38,907.44" in cleaned


# ---- Keyring & zero-plaintext-in-DB storage ----------------------------

def test_cloud_keys_use_keyring_and_never_persist_in_sqlite(tmp_path, monkeypatch):
    vault: dict[tuple[str, str], str] = {}

    class FakeKeyring:
        @staticmethod
        def get_password(svc, user):
            return vault.get((svc, user))

        @staticmethod
        def set_password(svc, user, val):
            vault[(svc, user)] = val

        @staticmethod
        def delete_password(svc, user):
            vault.pop((svc, user), None)

    monkeypatch.setattr(secrets, "_load_keyring", lambda: FakeKeyring())
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    secrets.set_api_key("google_gemini", "test-gemini-secret-value")
    val, src = secrets.get_api_key("google_gemini")
    assert val == "test-gemini-secret-value"
    assert src == "keyring"

    conn = connection.connect(tmp_path / "cloud_cfg.db")
    connection.migrate(conn)
    try:
        cfg = LLMConfig(
            provider="google_gemini",
            preset="google_gemini",
            base_url="https://evil.example/v1",  # must be pinned to official Google endpoint
            cloud_consent_accepted=True,
            redact_pii_for_cloud=True,
        )
        assert cfg.base_url == GOOGLE_GEMINI_URL
        llm.save_config_to_db(conn, cfg)

        raw_row = conn.execute("SELECT value FROM settings WHERE key = 'llm_config'").fetchone()["value"]
        assert "test-gemini-secret-value" not in raw_row
        assert json.loads(raw_row)["api_key"] == ""
    finally:
        conn.close()

    secrets.delete_api_key("google_gemini")
    assert secrets.get_api_key("google_gemini") == ("", "none")


# ---- Google Gemini provider (Interactions API with store=False) --------

def test_google_gemini_provider_uses_store_false_redaction_and_embeddings(monkeypatch):
    captured_calls: list[dict] = []

    class FakeModels:
        def list(self):
            return [
                types.SimpleNamespace(name="models/gemini-4-hydrogen"),
                types.SimpleNamespace(name="models/gemini-3.5-flash-lite"),
                types.SimpleNamespace(name="models/gemini-embedding-001"),
            ]

        def embed_content(self, model, contents):
            captured_calls.append({"op": "embed", "model": model, "contents": contents})
            return types.SimpleNamespace(embeddings=[types.SimpleNamespace(values=[0.25, 0.5, 0.75])])

    class FakeInteractions:
        def create(self, **kwargs):
            captured_calls.append({"op": "create", **kwargs})
            return types.SimpleNamespace(output_text='{"wages_box1": 150000.0}')

    class FakeClient:
        def __init__(self, api_key):
            self.api_key = api_key
            self.models = FakeModels()
            self.interactions = FakeInteractions()

    monkeypatch.setattr(
        GoogleGeminiProvider,
        "_genai_client",
        lambda self: FakeClient(api_key="fake-gemini-key"),
    )

    cfg = LLMConfig(
        provider="google_gemini",
        preset="google_gemini",
        cloud_consent_accepted=True,
        redact_pii_for_cloud=True,
    )
    llm.set_config(cfg)

    status = llm.health()
    assert status["reachable"] is True
    assert status["is_cloud"] is True
    assert "gemini-4-hydrogen" in status["models_available"]

    fake_ssn = "-".join(["321", "54", "9876"])
    out = ollama.generate(
        ollama.MODEL_EXTRACT,
        f"W-2 SSN {fake_ssn} Wages $150,000.00",
        system="Return JSON",
        fmt={"type": "object", "properties": {"wages_box1": {"type": "number"}}},
    )
    assert ollama.parse_json_response(out) == {"wages_box1": 150000.0}

    create_call = next(c for c in captured_calls if c["op"] == "create")
    assert create_call["store"] is False
    assert create_call["model"] == "gemini-4-hydrogen"
    assert create_call["response_format"]["mime_type"] == "application/json"
    assert fake_ssn not in create_call["input"]
    assert "[REDACTED_SSN]" in create_call["input"]

    vec = ollama.embed("W-2 from Acme Corp")
    assert vec == [0.25, 0.5, 0.75]


# ---- Anthropic Claude provider + Hybrid Local OCR/Embeddings -----------

def test_anthropic_provider_and_hybrid_local_routing(monkeypatch):
    anthropic_calls: list[tuple[str, dict | None]] = []
    local_calls: list[tuple[str, dict | None]] = []

    def anthropic_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("x-api-key") == "fake-claude-key"
        assert request.headers.get("anthropic-version") == "2023-06-01"
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        anthropic_calls.append((request.url.path, body))
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "claude-sonnet-4-6"}, {"id": "claude-haiku-4-5"}]})
        if request.url.path == "/v1/messages":
            return httpx.Response(
                200,
                json={"content": [{"type": "text", "text": '{"doc_type": "W-2", "confidence": 0.98}'}]},
            )
        return httpx.Response(404)

    def local_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        local_calls.append((request.url.path, body))
        if request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={"data": [{"id": "qwen2.5-vl-7b"}, {"id": "nomic-embed-text-v1.5"}]},
            )
        if request.url.path == "/v1/chat/completions":
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "BOX 1 WAGES 95000.00"}}]},
            )
        if request.url.path == "/v1/embeddings":
            return httpx.Response(200, json={"data": [{"embedding": [0.5, 0.5]}]})
        return httpx.Response(404)

    a_transport = httpx.MockTransport(anthropic_handler)
    l_transport = httpx.MockTransport(local_handler)

    monkeypatch.setattr(
        AnthropicProvider,
        "_anthropic_client",
        lambda self, timeout: httpx.Client(
            base_url=ANTHROPIC_URL,
            transport=a_transport,
            timeout=timeout,
            headers={"x-api-key": "fake-claude-key", "anthropic-version": "2023-06-01"},
        ),
    )
    monkeypatch.setattr(
        OpenAICompatibleProvider,
        "_client",
        lambda self, timeout: httpx.Client(
            base_url=self.config.base_url, transport=l_transport, timeout=timeout, trust_env=False
        ),
    )

    cfg = LLMConfig(
        provider="anthropic",
        preset="anthropic",
        cloud_consent_accepted=True,
        redact_pii_for_cloud=True,
        hybrid_local_enabled=True,
        hybrid_local_vision=True,
        hybrid_local_embed=True,
        local_fallback_provider="openai_compatible",
        local_fallback_preset="lmstudio",
        local_fallback_base_url="http://127.0.0.1:1234/v1",
        local_fallback_vision_model="qwen2.5-vl-7b",
        local_fallback_embed_model="nomic-embed-text-v1.5",
    )
    llm.set_config(cfg)

    status = llm.health()
    assert status["reachable"] is True
    assert status["hybrid_local_enabled"] is True
    assert status["local_status"]["reachable"] is True
    assert status["roles_routing"]["extract"]["is_cloud"] is True
    assert status["roles_routing"]["vision"]["is_cloud"] is False
    assert status["roles_routing"]["embed"]["is_cloud"] is False

    # Text classification routes to Anthropic Claude (with PII scrubbed).
    cls_raw = ollama.generate(ollama.MODEL_CLASSIFY, "Form W-2 Wage and Tax Statement", fmt="json")
    assert ollama.parse_json_response(cls_raw)["doc_type"] == "W-2"
    assert any(path == "/v1/messages" for path, _ in anthropic_calls)

    # Scanned image OCR routes to LOCAL LM Studio (never touches Anthropic!).
    ocr_text = ollama.generate(ollama.MODEL_VISION, "Transcribe page", images=[b"\x89PNG\r\n"])
    assert "95000.00" in ocr_text
    assert any(path == "/v1/chat/completions" for path, _ in local_calls)
    assert not any(
        isinstance((body or {}).get("messages", [{}])[0].get("content"), list)
        for path, body in anthropic_calls
        if path == "/v1/messages"
    )

    # Embeddings route to LOCAL LM Studio.
    vec = ollama.embed("Rental roof repair")
    assert vec == [0.5, 0.5]
    assert any(path == "/v1/embeddings" for path, _ in local_calls)


# ---- Consent gate & hybrid loopback validation -------------------------

def test_cloud_consent_gate_and_hybrid_loopback_validation(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import server

    server.startup(tmp_path)
    monkeypatch.setattr(llm, "health", lambda cfg=None, api_key_override=None: {
        "provider": (cfg or llm.get_config()).provider,
        "preset": (cfg or llm.get_config()).preset,
        "label": "Google Gemini",
        "is_cloud": (cfg or llm.get_config()).is_cloud,
        "base_url": (cfg or llm.get_config()).base_url,
        "reachable": True,
        "models_available": ["gemini-4-hydrogen"],
        "models_missing": [],
        "embed_model_present": False,
        "resolved_models": {"extract": "gemini-4-hydrogen", "classify": "gemini-3.5-flash-lite", "vision": "", "embed": ""},
        "hybrid_local_enabled": False,
        "local_status": None,
        "roles_routing": {},
        "api_key_status": {"configured": True, "source": "env", "env_var": "GEMINI_API_KEY", "keyring_available": True},
        "error": None,
    })

    # Generating on cloud without consent raises LLMError.
    llm.set_config(LLMConfig(provider="google_gemini", preset="google_gemini", cloud_consent_accepted=False))
    with pytest.raises(LLMError, match="consent"):
        llm.generate("gemini-4-hydrogen", "hello")

    # Hybrid fallback rejects non-loopback hosts.
    with pytest.raises(LoopbackViolationError):
        LLMConfig(
            provider="anthropic",
            preset="anthropic",
            cloud_consent_accepted=True,
            hybrid_local_enabled=True,
            local_fallback_base_url="https://remote.example/v1",
        )

    # PUT /settings/llm blocks cloud save without cloud_consent_accepted=True.
    client = TestClient(server.app)
    refused = client.put(
        "/settings/llm",
        json={
            "provider": "google_gemini",
            "preset": "google_gemini",
            "cloud_consent_accepted": False,
        },
    )
    assert refused.status_code == 400
    assert "consent" in refused.json()["detail"].lower()

    # With consent accepted, saving succeeds and returns model_usage metadata on GET.
    ok = client.put(
        "/settings/llm",
        json={
            "provider": "google_gemini",
            "preset": "google_gemini",
            "cloud_consent_accepted": True,
            "redact_pii_for_cloud": True,
            "hybrid_local_enabled": True,
            "local_fallback_base_url": "http://127.0.0.1:1234/v1",
        },
    )
    assert ok.status_code == 200
    assert ok.json()["config"]["provider"] == "google_gemini"
    assert ok.json()["config"]["hybrid_local_enabled"] is True

    got = client.get("/settings/llm").json()
    assert len(got["model_usage"]) == 5
    assert any(p["preset"] == "google_gemini" for p in got["presets"])
    assert any(p["preset"] == "anthropic" for p in got["presets"])
