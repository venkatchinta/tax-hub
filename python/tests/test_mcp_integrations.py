"""Tests for MCP connector configuration, security guards, marketplace catalog, stdio/HTTP transport, and preview-before-import YTD sync."""
from __future__ import annotations

import inspect
import json
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

import mcp_hub
from db import connection
from mcp_hub import client as mcp_client, config as mcp_config
from security import auth

TEMPLATE_SCRIPT = str(
    (Path(__file__).resolve().parent.parent.parent / "scripts" / "mcp_broker_template.py").resolve()
)


@pytest.fixture(autouse=True)
def _reset_auth_state(monkeypatch):
    monkeypatch.delenv("TAXHUB_SESSION_TOKEN", raising=False)
    auth.STATE.session_token = None
    auth.STATE.unlocked = True
    auth.STATE.vault_key = None
    auth.STATE.last_activity = time.monotonic()
    yield
    auth.STATE.session_token = None
    auth.STATE.unlocked = True
    auth.STATE.vault_key = None


@pytest.fixture
def conn(tmp_path):
    db = connection.connect(tmp_path / "app.db")
    connection.migrate(db)
    yield db
    db.close()


# ---- URL Loopback & Remote Consent Guards ------------------------------

def test_mcp_url_loopback_and_consent_security_rules():
    assert mcp_hub.validate_mcp_url("http://127.0.0.1:8765/mcp/") == "http://127.0.0.1:8765/mcp"
    assert mcp_hub.validate_mcp_url("http://localhost:9000/mcp") == "http://localhost:9000/mcp"
    assert mcp_hub.validate_mcp_url("http://[::1]:8765/mcp") == "http://[::1]:8765/mcp"

    # Remote blocked without consent
    with pytest.raises(mcp_hub.MCPSecurityError):
        mcp_hub.validate_mcp_url("https://mcp.example.com/mcp")

    with pytest.raises(mcp_hub.MCPSecurityError):
        mcp_hub.validate_mcp_url("https://mcp.example.com/mcp", allow_remote=True, remote_consent_accepted=False)

    # Remote HTTP always blocked even with consent
    with pytest.raises(mcp_hub.MCPSecurityError):
        mcp_hub.validate_mcp_url("http://mcp.example.com/mcp", allow_remote=True, remote_consent_accepted=True)

    # Remote HTTPS allowed only when both allow_remote & explicit consent are accepted
    assert (
        mcp_hub.validate_mcp_url(
            "https://mcp.example.com/mcp",
            allow_remote=True,
            remote_consent_accepted=True,
        )
        == "https://mcp.example.com/mcp"
    )


# ---- Persistence & No Plaintext Secrets in SQLite ----------------------

def test_connector_persistence_and_no_plaintext_secrets_in_sqlite(conn, monkeypatch):
    vault_store: dict[str, str] = {}

    class FakeKeyring:
        def get_password(self, service, account):
            return vault_store.get(f"{service}:{account}")

        def set_password(self, service, account, value):
            vault_store[f"{service}:{account}"] = value

        def delete_password(self, service, account):
            vault_store.pop(f"{service}:{account}", None)

    monkeypatch.setattr(mcp_config, "_load_keyring", lambda: FakeKeyring())

    connector = mcp_hub.MCPConnector(
        id="local-bridge",
        name="Local Bridge",
        transport="http",
        url="http://127.0.0.1:8765/mcp",
        env_keys=["AUTH_TOKEN"],
        source_label="Robinhood MCP",
    )
    mcp_hub.upsert_connector(conn, connector)
    secret_marker = "demo-local-token-xyz-999"
    mcp_hub.set_connector_secret(connector.id, "AUTH_TOKEN", secret_marker)

    # Verify SQLite settings row never stores the secret value
    raw = connection.get_setting(conn, mcp_config.SETTINGS_KEY)
    assert raw is not None
    assert secret_marker not in raw

    status = mcp_hub.connector_secret_status(connector)
    assert status["AUTH_TOKEN"] == {"configured": True, "source": "keyring"}

    # Deleting connector wipes both DB entry and keyring secret
    assert mcp_hub.delete_connector(conn, "local-bridge") is True
    assert mcp_hub.load_connectors(conn) == []
    assert mcp_hub.get_connector_secret("local-bridge", "AUTH_TOKEN") == ("", "none")


# ---- Curated Marketplace Catalog ---------------------------------------

def test_curated_marketplace_catalog_has_starter_and_real_plugins():
    catalog = mcp_hub.get_marketplace_catalog()
    by_id = {entry["id"]: entry for entry in catalog}
    assert "taxhub-local-broker-ytd" in by_id
    assert by_id["taxhub-local-broker-ytd"]["privacy_tier"] == "local_only"
    assert "fetch_ytd_pnl" in by_id["taxhub-local-broker-ytd"]["standard_tools_supported"]

    marketplace_ids = {entry.get("marketplace_id") for entry in catalog if entry.get("marketplace_id")}
    assert {
        "antigravity-plugins-official/plugin/gdrive",
        "antigravity-plugins-official/plugin/gmail",
        "antigravity-plugins-official/plugin/gsheets",
        "antigravity-plugins-partners/plugin/zohobooks-antigravity",
        "antigravity-plugins-partners/plugin/stripe",
        "antigravity-plugins-partners/plugin/dropbox",
        "antigravity-plugins-partners/plugin/notion",
    } <= marketplace_ids


# ---- Real End-to-End Stdio MCP Server Protocol (--demo & CSV) ----------

def test_stdio_mcp_demo_server_probe_and_preview():
    connector = mcp_hub.MCPConnector(
        id="starter-demo",
        name="Starter Demo MCP",
        transport="stdio",
        command=sys.executable,
        args=[TEMPLATE_SCRIPT, "--demo", "--source-label", "Demo Broker MCP"],
        source_label="Demo Broker MCP",
        country_code="US",
    )

    probe = mcp_hub.probe_connector(connector, timeout=10.0)
    assert probe["reachable"] is True
    assert probe["supports_ytd_contract"] is True
    assert set(probe["supported_standard_tools"]) == {
        "fetch_ytd_pnl",
        "fetch_dividends_interest",
        "fetch_statements",
    }

    preview = mcp_hub.preview_ytd_import(connector, tax_year=2026, month="2026-06", timeout=10.0)
    assert preview["committed"] is False
    snap = preview["preview_snapshot"]
    assert snap["source_type"] == "mcp"
    assert snap["source_label"] == "Demo Broker MCP"
    assert snap["month"] == "2026-06"
    assert snap["st_gain_loss_ytd"] == 1250.0
    assert snap["lt_gain_loss_ytd"] == 3400.0
    assert snap["ordinary_dividends_ytd"] == 420.0
    assert snap["interest_ytd"] == 185.0
    assert len(preview["statements"]) == 1


def test_http_mcp_client_supports_json_sse_and_trust_env_false(monkeypatch):
    # Ensure httpx client uses trust_env=False so localhost requests skip proxies
    src = inspect.getsource(mcp_client._http_rpc_session)
    assert "trust_env=False" in src

    class FakeResponse:
        def __init__(self, body, content_type="application/json", headers=None):
            self._body = body
            self.headers = {"content-type": content_type, **(headers or {})}

        def raise_for_status(self):
            return None

        def json(self):
            return json.loads(self._body)

        @property
        def text(self):
            return self._body

    class FakeClient:
        def __init__(self, **kwargs):
            assert kwargs.get("trust_env") is False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            method = json["method"]
            req_id = json.get("id")
            if method == "initialize":
                return FakeResponse(
                    '{"jsonrpc":"2.0","id":1,"result":{"serverInfo":{"name":"loopback-bridge"}}}',
                    headers={"mcp-session-id": "sess-1"},
                )
            if method == "notifications/initialized":
                return FakeResponse("{}")
            if method == "tools/list":
                sse = (
                    'data: {"jsonrpc":"2.0","id":' + str(req_id) + ',"result":{"tools":'
                    '[{"name":"fetch_ytd_pnl"},{"name":"fetch_dividends_interest"}]}}\n\n'
                )
                return FakeResponse(sse, content_type="text/event-stream")
            return FakeResponse(
                '{"jsonrpc":"2.0","id":' + str(req_id) + ',"result":{"content":[{"type":"text","text":"{\\"st_gain_loss_ytd\\": 550.0}"}]}}'
            )

    monkeypatch.setattr(httpx, "Client", FakeClient)

    connector = mcp_hub.MCPConnector(
        id="loopback-test",
        name="Loopback Bridge",
        transport="http",
        url="http://127.0.0.1:8765/mcp",
    )
    probe = mcp_hub.probe_connector(connector)
    assert probe["reachable"] is True
    assert probe["supports_ytd_contract"] is True
    tool_out = mcp_hub.call_tool(connector, "fetch_ytd_pnl", {"tax_year": 2026})
    assert tool_out["st_gain_loss_ytd"] == 550.0


# ---- FastAPI End-to-End Preview-Before-Import & Forecast Integration ---

def test_mcp_fastapi_csv_preview_confirm_import_and_forecast(tmp_path):
    import server

    csv_dir = tmp_path / "broker_exports"
    csv_dir.mkdir()
    (csv_dir / "robinhood_2025.csv").write_text(
        "\n".join([
            "Activity Date,Process Date,Settle Date,Instrument,Description,Trans Code,Quantity,Price,Amount",
            '01/10/2025,01/10/2025,01/12/2025,AAPL,Apple Buy,BUY,10,$150.00,"($1,500.00)"',
            '06/15/2025,06/15/2025,06/17/2025,AAPL,Apple Sell,SELL,10,$180.00,"$1,800.00"',
            '06/20/2025,06/20/2025,06/20/2025,AAPL,Cash Div,CDIV,0,,$50.00',
        ]),
        encoding="utf-8",
    )

    server.startup(tmp_path)
    client = TestClient(server.app)

    assert client.put("/years/2025/profile", json={"profile": {"filing_status": "single"}}).status_code == 200

    # Catalog endpoint
    cat_res = client.get("/mcp/catalog")
    assert cat_res.status_code == 200
    assert len(cat_res.json()["catalog"]) >= 5

    # Remote HTTP rejected without consent
    bad = client.post("/mcp/connectors", json={
        "name": "Remote Unsafe",
        "transport": "http",
        "url": "https://mcp.example.com/mcp",
        "allow_remote": False,
    })
    assert bad.status_code == 400

    # Save stdio connector pointing to real template script + local CSV folder
    save_res = client.post("/mcp/connectors", json={
        "id": "rh-local-csv",
        "name": "Robinhood Local CSV MCP",
        "transport": "stdio",
        "command": sys.executable,
        "args": [TEMPLATE_SCRIPT, "--csv-dir", str(csv_dir), "--source-label", "Robinhood MCP"],
        "source_label": "Robinhood MCP",
        "country_code": "US",
    })
    assert save_res.status_code == 200

    # Test / Discover
    test_res = client.post("/mcp/connectors/rh-local-csv/test")
    assert test_res.status_code == 200
    assert test_res.json()["reachable"] is True
    assert test_res.json()["supports_ytd_contract"] is True

    # Preview YTD P&L -> MUST NOT write to monthly_ytd_snapshots yet
    prev_res = client.post("/mcp/connectors/rh-local-csv/preview-ytd", json={"tax_year": 2025})
    assert prev_res.status_code == 200
    prev_body = prev_res.json()
    assert prev_body["committed"] is False
    assert prev_body["preview_snapshot"]["st_gain_loss_ytd"] == pytest.approx(300.0, abs=0.01)
    assert prev_body["preview_snapshot"]["ordinary_dividends_ytd"] == pytest.approx(50.0, abs=0.01)
    assert client.get("/years/2025/ytd-snapshots").json()["snapshots"] == []

    # Confirm & Import into 2025 Forecast
    imp_res = client.post("/years/2025/mcp/import-ytd", json={"snapshot": prev_body["preview_snapshot"]})
    assert imp_res.status_code == 200
    assert imp_res.json()["committed"] is True

    snaps = client.get("/years/2025/ytd-snapshots").json()["snapshots"]
    assert len(snaps) == 1
    assert snaps[0]["source_type"] == "mcp"
    assert snaps[0]["source_label"] == "Robinhood MCP"

    fc_res = client.get("/years/2025/forecast?annualize=false")
    assert fc_res.status_code == 200
    fc = fc_res.json()
    assert fc["income_summary"]["st_gain_loss"] == pytest.approx(300.0, abs=0.01)
    assert fc["income_summary"]["ordinary_dividends"] == pytest.approx(50.0, abs=0.01)

    # Delete connector cleanly
    assert client.delete("/mcp/connectors/rh-local-csv").status_code == 200
    assert client.get("/mcp/connectors").json()["connectors"] == []
