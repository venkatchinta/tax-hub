"""MCP connector configuration, URL loopback/consent guard, SQLite persistence, and OS Keychain secrets."""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
from dataclasses import asdict, dataclass, field
from urllib.parse import urlparse

from db import connection
from llm.secrets import KeyringUnavailableError, _load_keyring

log = logging.getLogger(__name__)

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
VALID_TRANSPORTS = ("stdio", "http")
SETTINGS_KEY = "mcp_connectors"
MCP_KEYRING_SERVICE = "tax-document-hub-mcp"


class MCPSecurityError(ValueError):
    """Raised when an MCP endpoint violates loopback/HTTPS or consent security rules."""


def validate_mcp_url(
    url: str,
    allow_remote: bool = False,
    remote_consent_accepted: bool = False,
) -> str:
    """Enforce loopback-only HTTP/HTTPS by default; require explicit consent + HTTPS for remote endpoints."""
    raw = (url or "").strip().rstrip("/")
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https") or not parsed.netloc:
        raise MCPSecurityError(
            f"Invalid MCP server URL '{url}'. Expected http://127.0.0.1:... or https://..."
        )

    host = (parsed.hostname or "").strip().lower().strip("[]")
    if not host:
        raise MCPSecurityError(f"MCP URL '{url}' must include a hostname.")

    if host not in LOOPBACK_HOSTS:
        if not (allow_remote and remote_consent_accepted):
            raise MCPSecurityError(
                f"Non-loopback MCP endpoint '{host}' is blocked by default. "
                "Enable remote opt-in and accept explicit consent to allow a remote MCP server."
            )
        if scheme != "https":
            raise MCPSecurityError(
                f"Remote MCP server '{host}' must use HTTPS (plain HTTP is only allowed on localhost)."
            )
    return raw


def _slug_id(raw: str, fallback: str = "connector") -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", (raw or "").strip().lower()).strip("-_")
    return cleaned or fallback


@dataclass
class MCPConnector:
    id: str
    name: str
    transport: str = "stdio"
    enabled: bool = True
    read_only: bool = True
    command: str = ""
    args: list[str] = field(default_factory=list)
    cwd: str | None = None
    env_keys: list[str] = field(default_factory=list)
    url: str = ""
    allow_remote: bool = False
    remote_consent_accepted: bool = False
    catalog_id: str | None = None
    source_label: str = ""
    country_code: str = "US"
    notes: str = ""

    def __post_init__(self) -> None:
        self.name = (self.name or "").strip()
        if not self.name:
            raise ValueError("MCP connector name is required.")

        self.id = _slug_id(self.id or self.name)
        self.transport = (self.transport or "stdio").strip().lower()
        if self.transport not in VALID_TRANSPORTS:
            raise ValueError(f"Unsupported MCP transport '{self.transport}'. Expected stdio or http.")

        self.enabled = bool(self.enabled)
        self.read_only = bool(self.read_only)
        self.command = (self.command or "").strip()
        self.args = [str(a) for a in (self.args or []) if str(a) != ""]
        self.cwd = (self.cwd or "").strip() or None
        self.env_keys = [
            str(k).strip()
            for k in (self.env_keys or [])
            if str(k).strip()
        ]
        self.allow_remote = bool(self.allow_remote)
        self.remote_consent_accepted = bool(self.remote_consent_accepted)
        self.catalog_id = (self.catalog_id or "").strip() or None
        self.source_label = (self.source_label or self.name).strip()
        self.country_code = (self.country_code or "US").strip().upper()
        self.notes = (self.notes or "").strip()

        if self.transport == "stdio":
            if not self.command:
                raise ValueError("stdio MCP connector requires a command executable.")
            self.url = ""
        else:
            self.url = validate_mcp_url(
                self.url,
                allow_remote=self.allow_remote,
                remote_consent_accepted=self.remote_consent_accepted,
            )

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> MCPConnector:
        known = set(cls.__dataclass_fields__)
        filtered = {k: v for k, v in (data or {}).items() if k in known}
        return cls(**filtered)


# ---- OS Keychain secrets (NEVER stored in SQLite) ----------------------

def secret_account_name(connector_id: str, key_name: str) -> str:
    return f"{_slug_id(connector_id)}:{(key_name or '').strip()}"


def get_connector_secret(connector_id: str, key_name: str) -> tuple[str, str]:
    """Return (secret_value, source) where source is 'keyring', 'env', or 'none'."""
    key = (key_name or "").strip()
    if not key:
        return "", "none"

    kr = _load_keyring()
    if kr is not None:
        try:
            stored = kr.get_password(MCP_KEYRING_SERVICE, secret_account_name(connector_id, key))
            if stored:
                return stored.strip(), "keyring"
        except Exception as exc:
            log.warning("could not read MCP keyring secret %s:%s: %s", connector_id, key, exc)

    env_val = (os.environ.get(key) or "").strip()
    if env_val:
        return env_val, "env"
    return "", "none"


def set_connector_secret(connector_id: str, key_name: str, value: str) -> None:
    key = (key_name or "").strip()
    if not key:
        return
    cleaned = (value or "").strip()
    if not cleaned:
        delete_connector_secret(connector_id, key)
        return

    kr = _load_keyring()
    if kr is None:
        raise KeyringUnavailableError(
            "OS credential store (keyring) is unavailable on this system. "
            f"Set environment variable '{key}' instead — Tax Document Hub never stores MCP secrets in app.db."
        )
    try:
        kr.set_password(MCP_KEYRING_SERVICE, secret_account_name(connector_id, key), cleaned)
    except Exception as exc:
        raise KeyringUnavailableError(f"Could not save MCP secret in OS keychain: {exc}") from exc


def delete_connector_secret(connector_id: str, key_name: str) -> None:
    key = (key_name or "").strip()
    if not key:
        return
    kr = _load_keyring()
    if kr is None:
        return
    try:
        kr.delete_password(MCP_KEYRING_SERVICE, secret_account_name(connector_id, key))
    except Exception:
        pass


def connector_secret_status(connector: MCPConnector) -> dict[str, dict]:
    keys = list(connector.env_keys)
    if connector.transport == "http" and "AUTH_TOKEN" not in keys:
        keys.append("AUTH_TOKEN")
    out: dict[str, dict] = {}
    for k in dict.fromkeys(keys):
        _, source = get_connector_secret(connector.id, k)
        out[k] = {"configured": source != "none", "source": source}
    return out


# ---- SQLite settings persistence ---------------------------------------

def load_connectors(conn: sqlite3.Connection) -> list[MCPConnector]:
    raw = connection.get_setting(conn, SETTINGS_KEY)
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except ValueError:
        return []
    connectors: list[MCPConnector] = []
    for item in items if isinstance(items, list) else []:
        try:
            connectors.append(MCPConnector.from_dict(item))
        except Exception as exc:
            log.warning("skipping invalid stored MCP connector: %s", exc)
    return connectors


def save_connectors(conn: sqlite3.Connection, connectors: list[MCPConnector]) -> None:
    payload = [c.to_dict() for c in connectors]
    connection.set_setting(conn, SETTINGS_KEY, json.dumps(payload))


def get_connector(conn: sqlite3.Connection, connector_id: str) -> MCPConnector | None:
    target = _slug_id(connector_id)
    for c in load_connectors(conn):
        if c.id == target or c.id == connector_id:
            return c
    return None


def upsert_connector(conn: sqlite3.Connection, connector: MCPConnector) -> MCPConnector:
    existing = load_connectors(conn)
    replaced = False
    next_list: list[MCPConnector] = []
    for item in existing:
        if item.id == connector.id:
            next_list.append(connector)
            replaced = True
        else:
            next_list.append(item)
    if not replaced:
        next_list.append(connector)
    save_connectors(conn, next_list)
    return connector


def delete_connector(conn: sqlite3.Connection, connector_id: str) -> bool:
    existing = load_connectors(conn)
    target = get_connector(conn, connector_id)
    if not target:
        return False
    remaining = [c for c in existing if c.id != target.id]
    save_connectors(conn, remaining)
    for k in list(dict.fromkeys([*target.env_keys, "AUTH_TOKEN"])):
        delete_connector_secret(target.id, k)
    return True
