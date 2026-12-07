"""Pure-Python JSON-RPC 2.0 MCP client for local stdio & loopback/HTTPS HTTP servers."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from typing import Any

import httpx

from mcp_hub.config import MCPConnector, get_connector_secret, validate_mcp_url

PROTOCOL_VERSION = "2024-11-05"
STANDARD_YTD_TOOLS = ("fetch_ytd_pnl", "fetch_dividends_interest", "fetch_statements")


class MCPClientError(RuntimeError):
    """Raised when communicating with or parsing responses from an MCP server fails."""


def _build_env(connector: MCPConnector) -> dict[str, str]:
    env = os.environ.copy()
    for key in connector.env_keys:
        val, _ = get_connector_secret(connector.id, key)
        if val:
            env[key] = val
    return env


def _stdio_rpc_session(
    connector: MCPConnector,
    requests: list[tuple[str, dict | None]],
    timeout: float = 15.0,
) -> tuple[dict, list[dict]]:
    """Run initialize + a sequence of JSON-RPC requests over stdio."""
    env = _build_env(connector)
    try:
        proc = subprocess.Popen(
            [connector.command, *connector.args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=connector.cwd or None,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError as exc:
        raise MCPClientError(f"Failed to start MCP stdio command '{connector.command}': {exc}") from exc

    line_queue: queue.Queue[str | None] = queue.Queue()

    def _reader() -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                line_queue.put(line)
        finally:
            line_queue.put(None)

    threading.Thread(target=_reader, daemon=True).start()

    def _send(payload: dict) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(payload) + "\n")
        proc.stdin.flush()

    def _read_response(expected_id: int) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise MCPClientError(f"MCP stdio server '{connector.name}' timed out waiting for id={expected_id}.")
            try:
                line = line_queue.get(timeout=rem)
            except queue.Empty as exc:
                raise MCPClientError(f"MCP stdio server '{connector.name}' timed out waiting for response.") from exc
            if line is None:
                stderr_text = ""
                if proc.stderr is not None:
                    try:
                        stderr_text = proc.stderr.read().strip()
                    except Exception:
                        pass
                raise MCPClientError(
                    f"MCP stdio server '{connector.name}' closed stdout unexpectedly"
                    + (f": {stderr_text[:300]}" if stderr_text else ".")
                )
            stripped = line.strip()
            if not stripped:
                continue
            try:
                msg = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict) or msg.get("id") != expected_id:
                continue
            if "error" in msg and msg["error"]:
                err = msg["error"]
                raise MCPClientError(f"MCP error {err.get('code', '')}: {err.get('message', err)}")
            return msg.get("result") or {}

    try:
        _send({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "tax-document-hub", "version": "1.0.0"},
            },
        })
        init_res = _read_response(1)
        _send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

        results: list[dict] = []
        next_id = 2
        for method, params in requests:
            _send({
                "jsonrpc": "2.0",
                "id": next_id,
                "method": method,
                "params": params or {},
            })
            results.append(_read_response(next_id))
            next_id += 1
        return init_res, results
    finally:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _decode_http_rpc_response(resp: httpx.Response, expected_id: int) -> dict:
    content_type = (resp.headers.get("content-type") or "").lower()
    if "text/event-stream" in content_type:
        for raw_line in resp.text.splitlines():
            line = raw_line.strip()
            if not line.startswith("data:"):
                continue
            body_text = line[5:].strip()
            if not body_text:
                continue
            try:
                msg = json.loads(body_text)
            except json.JSONDecodeError:
                continue
            if isinstance(msg, dict) and (msg.get("id") == expected_id or "result" in msg or "error" in msg):
                if msg.get("error"):
                    err = msg["error"]
                    raise MCPClientError(f"MCP error {err.get('code', '')}: {err.get('message', err)}")
                return msg.get("result") or {}
        raise MCPClientError("MCP SSE response did not contain a valid JSON-RPC payload.")

    try:
        msg = resp.json()
    except Exception as exc:
        raise MCPClientError(f"Invalid JSON from MCP HTTP server: {exc}") from exc

    if isinstance(msg, list):
        msg = next((m for m in msg if isinstance(m, dict) and m.get("id") == expected_id), msg[0] if msg else {})
    if isinstance(msg, dict) and msg.get("error"):
        err = msg["error"]
        raise MCPClientError(f"MCP error {err.get('code', '')}: {err.get('message', err)}")
    return (msg.get("result") or {}) if isinstance(msg, dict) else {}


def _http_rpc_session(
    connector: MCPConnector,
    requests: list[tuple[str, dict | None]],
    timeout: float = 15.0,
) -> tuple[dict, list[dict]]:
    url = validate_mcp_url(
        connector.url,
        allow_remote=connector.allow_remote,
        remote_consent_accepted=connector.remote_consent_accepted,
    )
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    token, _ = get_connector_secret(connector.id, "AUTH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            init_resp = client.post(
                url,
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": PROTOCOL_VERSION,
                        "capabilities": {},
                        "clientInfo": {"name": "tax-document-hub", "version": "1.0.0"},
                    },
                },
            )
            init_resp.raise_for_status()
            session_id = init_resp.headers.get("mcp-session-id")
            if session_id:
                headers["mcp-session-id"] = session_id
            init_res = _decode_http_rpc_response(init_resp, 1)

            try:
                client.post(
                    url,
                    headers=headers,
                    json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
                )
            except Exception:
                pass

            results: list[dict] = []
            next_id = 2
            for method, params in requests:
                r = client.post(
                    url,
                    headers=headers,
                    json={"jsonrpc": "2.0", "id": next_id, "method": method, "params": params or {}},
                )
                r.raise_for_status()
                results.append(_decode_http_rpc_response(r, next_id))
                next_id += 1
            return init_res, results
    except MCPClientError:
        raise
    except httpx.HTTPError as exc:
        raise MCPClientError(f"MCP HTTP request failed: {exc}") from exc


def _run_session(
    connector: MCPConnector,
    requests: list[tuple[str, dict | None]],
    timeout: float = 15.0,
) -> tuple[dict, list[dict]]:
    if connector.transport == "stdio":
        return _stdio_rpc_session(connector, requests, timeout=timeout)
    return _http_rpc_session(connector, requests, timeout=timeout)


def _extract_tool_payload(call_result: dict) -> dict[str, Any]:
    if isinstance(call_result.get("structuredContent"), dict):
        return call_result["structuredContent"]
    for item in call_result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            raw = (item.get("text") or "").strip()
            if not raw:
                continue
            try:
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, dict) else {"items": parsed}
            except json.JSONDecodeError:
                return {"text": raw}
    return {}


def probe_connector(connector: MCPConnector, timeout: float = 15.0) -> dict:
    """Connect, perform MCP initialize + tools/list, and check standard YTD tool support."""
    try:
        init_res, responses = _run_session(connector, [("tools/list", {})], timeout=timeout)
        tools = responses[0].get("tools") or []
        names = [t.get("name") for t in tools if isinstance(t, dict) and t.get("name")]
        supported_std = [t for t in STANDARD_YTD_TOOLS if t in names]
        return {
            "connector_id": connector.id,
            "reachable": True,
            "server_info": init_res.get("serverInfo") or {},
            "tools": tools,
            "supported_standard_tools": supported_std,
            "supports_ytd_contract": any(t in names for t in ("fetch_ytd_pnl", "fetch_dividends_interest")),
            "error": None,
        }
    except Exception as exc:
        return {
            "connector_id": connector.id,
            "reachable": False,
            "server_info": {},
            "tools": [],
            "supported_standard_tools": [],
            "supports_ytd_contract": False,
            "error": str(exc),
        }


def call_tool(
    connector: MCPConnector,
    tool_name: str,
    arguments: dict | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Invoke an MCP tool on the server and return parsed JSON / structured content."""
    _, responses = _run_session(
        connector,
        [("tools/call", {"name": tool_name, "arguments": arguments or {}})],
        timeout=timeout,
    )
    res = responses[0]
    if res.get("isError"):
        payload = _extract_tool_payload(res)
        raise MCPClientError(payload.get("text") or f"MCP tool '{tool_name}' returned an error.")
    return _extract_tool_payload(res)
