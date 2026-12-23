#!/usr/bin/env python3
"""Build a standalone PyInstaller sidecar bundle for Tax Document Hub.

Produces build/sidecar/taxhub-sidecar[.exe] containing FastAPI, SQLite migrations,
pdfplumber/PyMuPDF/ReportLab, multi-country tax rules, and the built-in MCP starter.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PYTHON_DIR = REPO_ROOT / "python"
DEFAULT_OUT_DIR = REPO_ROOT / "build" / "sidecar"
APP_NAME = "taxhub-sidecar"

COLLECT_DATA_PACKAGES = [
    "sqlite_vec",
]

COLLECT_ALL_PACKAGES = [
    "pymupdf",
    "pypdfium2",
    "pdfplumber",
    "reportlab",
    "keyring",
    "cryptography",
]

HIDDEN_IMPORTS = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "fastapi",
    "starlette",
    "pydantic",
    "httpx",
    "multipart",
    "tax_rules.us",
    "tax_rules.india",
    "mcp_hub.broker_stdio",
    "keyring.backends.Windows",
    "keyring.backends.macOS",
    "keyring.backends.SecretService",
]

EXCLUDED_MODULES = [
    "pytest",
    "tkinter",
    "_tkinter",
]


def _sidecar_binary(out_dir: Path) -> Path:
    exe = f"{APP_NAME}.exe" if sys.platform == "win32" else APP_NAME
    return out_dir / exe


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def build_sidecar(out_dir: Path, clean: bool = True) -> Path:
    work_dir = REPO_ROOT / "build" / "pyinstaller-work"
    dist_dir = REPO_ROOT / "build" / "pyinstaller-dist"
    spec_dir = REPO_ROOT / "build" / "pyinstaller-spec"

    if clean:
        for d in (work_dir, dist_dir, spec_dir, out_dir):
            if d.exists():
                shutil.rmtree(d)

    for d in (work_dir, dist_dir, spec_dir):
        d.mkdir(parents=True, exist_ok=True)

    migrations_src = PYTHON_DIR / "db" / "migrations"
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onedir",
        "--noconfirm",
        "--name",
        APP_NAME,
        "--paths",
        str(PYTHON_DIR),
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        "--specpath",
        str(spec_dir),
        "--add-data",
        f"{migrations_src}{os.pathsep}db/migrations",
    ]
    if clean:
        cmd.append("--clean")

    for pkg in COLLECT_DATA_PACKAGES:
        cmd.extend(["--collect-data", pkg])
    for pkg in COLLECT_ALL_PACKAGES:
        cmd.extend(["--collect-all", pkg])
    for mod in HIDDEN_IMPORTS:
        cmd.extend(["--hidden-import", mod])
    for mod in EXCLUDED_MODULES:
        cmd.extend(["--exclude-module", mod])

    cmd.append(str(PYTHON_DIR / "server.py"))

    print("Running PyInstaller:", " ".join(cmd))
    subprocess.run(cmd, check=True, cwd=str(REPO_ROOT))

    built_dir = dist_dir / APP_NAME
    if not built_dir.is_dir():
        raise RuntimeError(f"Expected PyInstaller output directory not found: {built_dir}")

    out_dir.parent.mkdir(parents=True, exist_ok=True)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    shutil.copytree(built_dir, out_dir)

    binary = _sidecar_binary(out_dir)
    if not binary.exists():
        raise RuntimeError(f"Expected bundled sidecar executable not found: {binary}")
    return binary


def smoke_test_sidecar(binary: Path, timeout_s: float = 60.0) -> None:
    """Verify both HTTP /health and --mcp-broker-stdio --demo modes on the frozen binary."""
    port = _find_free_port()
    with tempfile.TemporaryDirectory(prefix="taxhub-smoke-") as tmp:
        log_path = Path(tmp) / "sidecar.log"
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "TAXHUB_SESSION_TOKEN": "smoke-test-token"}
        with log_path.open("w+", encoding="utf-8", errors="replace") as log_file:
            proc = subprocess.Popen(
                [str(binary), "--port", str(port), "--data-root", tmp],
                cwd=str(binary.parent),
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
            try:
                deadline = time.monotonic() + timeout_s
                last_err: Exception | None = None
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        log_file.flush()
                        output = log_path.read_text(encoding="utf-8", errors="replace")
                        raise RuntimeError(
                            f"Sidecar exited prematurely (code {proc.returncode}):\n{output[-2000:]}"
                        )
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=10.0) as resp:
                            if resp.status == 200:
                                payload = json.loads(resp.read().decode("utf-8"))
                                print(f"Smoke test /health OK: {list(payload.keys())}")
                                break
                    except Exception as exc:
                        last_err = exc
                        time.sleep(0.4)
                else:
                    log_file.flush()
                    output = log_path.read_text(encoding="utf-8", errors="replace")
                    raise RuntimeError(
                        f"Sidecar /health did not respond within {timeout_s}s: {last_err}\n"
                        f"--- sidecar output ---\n{output[-2000:]}"
                    )
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    proc.kill()

    init_req = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "smoke-test", "version": "1.0.0"},
        },
    }) + "\n"
    mcp_res = subprocess.run(
        [str(binary), "--mcp-broker-stdio", "--demo"],
        input=init_req,
        text=True,
        capture_output=True,
        timeout=15.0,
        check=True,
    )
    first_line = next((ln for ln in mcp_res.stdout.splitlines() if ln.strip()), "")
    parsed = json.loads(first_line)
    server_name = parsed.get("result", {}).get("serverInfo", {}).get("name")
    if server_name != "taxhub-local-broker-mcp":
        raise RuntimeError(f"Unexpected MCP initialize response: {parsed}")
    print("Smoke test --mcp-broker-stdio OK")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build standalone PyInstaller sidecar for Tax Document Hub.")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--smoke-test", action="store_true", help="Run /health and MCP stdio checks after building")
    parser.add_argument("--no-clean", action="store_true", help="Skip cleaning PyInstaller cache dirs")
    args = parser.parse_args()

    binary = build_sidecar(args.out_dir, clean=not args.no_clean)
    print(f"Built sidecar binary: {binary}")
    if args.smoke_test:
        smoke_test_sidecar(binary)


if __name__ == "__main__":
    main()
