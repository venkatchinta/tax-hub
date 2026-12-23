"""Tests for Windows & macOS packaging configuration, icon generation, frozen paths, and release workflow."""
from __future__ import annotations

import inspect
import json
import subprocess
import sys
from pathlib import Path

import yaml
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "python"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import build_icons  # noqa: E402
from db import connection  # noqa: E402
from mcp_hub import catalog as mcp_catalog  # noqa: E402


def test_build_icons_generates_png_and_multires_ico(tmp_path):
    outputs = build_icons.generate_icons(tmp_path)
    assert outputs["png"].exists()
    assert outputs["ico"].exists()

    with Image.open(outputs["png"]) as png_img:
        assert png_img.size == (1024, 1024)
        assert png_img.mode == "RGBA"

    with Image.open(outputs["ico"]) as ico_img:
        assert ico_img.format == "ICO"
        assert (256, 256) in ico_img.info.get("sizes", set()) or ico_img.size[0] >= 16


def test_migrations_dir_resolves_all_sql_files():
    mig_dir = connection._resolve_migrations_dir()
    assert mig_dir.is_dir()
    files = sorted(p.name for p in mig_dir.glob("*.sql"))
    assert "001_initial.sql" in files
    assert "007_ytd_forecast_and_country.sql" in files


def test_catalog_uses_frozen_mcp_flag_when_packaged(monkeypatch):
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    dev_entry = next(e for e in mcp_catalog.get_marketplace_catalog() if e["id"] == "taxhub-local-broker-ytd")
    assert dev_entry["default_config"]["args"][0].endswith("mcp_broker_template.py")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    frozen_entry = next(e for e in mcp_catalog.get_marketplace_catalog() if e["id"] == "taxhub-local-broker-ytd")
    assert frozen_entry["default_config"]["args"] == ["--mcp-broker-stdio", "--demo"]


def test_server_mcp_broker_stdio_flag_responds_to_initialize_and_pnl():
    requests = "\n".join([
        json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "1.0.0"},
            },
        }),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
        json.dumps({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "fetch_ytd_pnl", "arguments": {"tax_year": 2026}},
        }),
    ]) + "\n"

    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "python" / "server.py"), "--mcp-broker-stdio", "--demo"],
        input=requests,
        text=True,
        capture_output=True,
        timeout=15.0,
        check=True,
    )
    lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert len(lines) == 3
    assert lines[0]["result"]["serverInfo"]["name"] == "taxhub-local-broker-mcp"
    tool_names = [t["name"] for t in lines[1]["result"]["tools"]]
    assert "fetch_ytd_pnl" in tool_names
    payload = json.loads(lines[2]["result"]["content"][0]["text"])
    assert payload["st_gain_loss_ytd"] == 1250.0


def test_release_workflow_and_package_json_structure():
    wf_path = REPO_ROOT / ".github" / "workflows" / "release.yml"
    assert wf_path.is_file()
    wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))

    triggers = wf.get("on") or wf.get(True)
    assert "workflow_dispatch" in triggers
    assert "v*" in triggers["push"]["tags"]

    jobs = wf["jobs"]
    assert "preflight" in jobs
    assert "package" in jobs
    assert "publish-release" in jobs

    preflight_text = json.dumps(jobs["preflight"])
    assert "privacy_check.py" in preflight_text

    matrix = jobs["package"]["strategy"]["matrix"]["include"]
    runners = {entry["runs_on"] for entry in matrix}
    assert "windows-latest" in runners
    assert "macos-15" in runners

    package_steps_text = json.dumps(jobs["package"]["steps"])
    assert "build_sidecar.py --smoke-test" in package_steps_text
    assert "build_icons.py" in package_steps_text

    pkg = json.loads((REPO_ROOT / "package.json").read_text(encoding="utf-8"))
    build_cfg = pkg["build"]
    assert any(r["from"] == "build/sidecar" and r["to"] == "sidecar" for r in build_cfg["extraResources"])
    assert build_cfg["win"]["target"][0]["target"] == "nsis"
    assert "dmg" in build_cfg["mac"]["target"]
    assert "zip" in build_cfg["mac"]["target"]


def test_local_llm_probe_caps_connect_timeout(monkeypatch):
    import httpx
    from llm.config import LLMConfig
    from llm.providers import OllamaProvider, OpenAICompatibleProvider

    seen_timeouts: list[httpx.Timeout] = []

    def fake_client(self, timeout):
        seen_timeouts.append(timeout)
        raise httpx.ConnectError("simulated closed loopback port")

    monkeypatch.setattr(OllamaProvider, "_client", fake_client)
    monkeypatch.setattr(OpenAICompatibleProvider, "_client", fake_client)

    ok_ollama, _, _ = OllamaProvider(LLMConfig(provider="ollama")).probe()
    ok_openai, _, _ = OpenAICompatibleProvider(
        LLMConfig(provider="openai_compatible", preset="lmstudio", base_url="http://127.0.0.1:1234/v1")
    ).probe()
    assert ok_ollama is False
    assert ok_openai is False
    assert len(seen_timeouts) == 2
    for t in seen_timeouts:
        assert isinstance(t, httpx.Timeout)
        assert t.connect is not None and t.connect <= 1.0


def test_requirements_pins_pymupdf_under_2_for_intel_mac():
    req_lines = [
        ln.strip()
        for ln in (REPO_ROOT / "python" / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    assert any(
        ln.startswith("pymupdf")
        and "<2.0" in ln
        and 'sys_platform == "darwin"' in ln
        and 'platform_machine == "x86_64"' in ln
        for ln in req_lines
    )


def test_smoke_test_sidecar_default_timeout():
    import build_sidecar

    sig = inspect.signature(build_sidecar.smoke_test_sidecar)
    assert sig.parameters["timeout_s"].default >= 60.0
