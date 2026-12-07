"""Local authentication, sidecar bearer token guard, and passphrase-derived vault key management.

Uses Python's stdlib hashlib.scrypt (zero extra native deps) for passphrase hashing
and key derivation, plus optional OS Keychain quick-unlock via keyring.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets as py_secrets
import sqlite3
import time

from db import connection

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
KEY_LEN = 32
MIN_PASSPHRASE_LEN = 6

KEYRING_VAULT_SERVICE = "tax-document-hub-vault"
KEYRING_VAULT_ACCOUNT = "passphrase"

SETTING_AUTH_ENABLED = "auth_enabled"
SETTING_AUTH_HASH = "auth_passphrase_hash"
SETTING_VAULT_SALT = "auth_vault_salt"
SETTING_VAULT_ENCRYPT = "auth_vault_encrypt"
SETTING_IDLE_TIMEOUT = "auth_idle_timeout_minutes"
SETTING_KEYCHAIN_UNLOCK = "auth_keychain_unlock"


class AuthError(ValueError):
    """Raised on invalid credentials or invalid auth configuration."""


def hash_passphrase(passphrase: str) -> str:
    """Hash a passphrase with a random 16-byte salt using scrypt."""
    if not passphrase or len(passphrase) < MIN_PASSPHRASE_LEN:
        raise AuthError(f"Passphrase must be at least {MIN_PASSPHRASE_LEN} characters.")
    salt = py_secrets.token_bytes(16)
    digest = hashlib.scrypt(
        passphrase.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=KEY_LEN,
    )
    return (
        f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}$"
        f"{base64.b64encode(salt).decode('ascii')}$"
        f"{base64.b64encode(digest).decode('ascii')}"
    )


def verify_passphrase(passphrase: str, stored_hash: str | None) -> bool:
    """Constant-time verification of a passphrase against a stored scrypt hash."""
    if not passphrase or not stored_hash:
        return False
    try:
        algo, n_s, r_s, p_s, salt_b64, digest_b64 = stored_hash.split("$")
        if algo != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        derived = hashlib.scrypt(
            passphrase.encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(expected),
        )
        return hmac.compare_digest(derived, expected)
    except Exception:
        return False


def derive_vault_key(passphrase: str, salt_b64: str) -> bytes:
    """Derive a 256-bit AES-GCM key in memory from passphrase + stored vault salt."""
    salt = base64.b64decode(salt_b64)
    return hashlib.scrypt(
        passphrase.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=KEY_LEN,
    )


def _load_keyring():
    try:
        import keyring  # noqa: PLC0415
        from keyring.backends import fail  # noqa: PLC0415

        if isinstance(keyring.get_keyring(), fail.Keyring):
            return None
        return keyring
    except Exception:
        return None


def keyring_available() -> bool:
    return _load_keyring() is not None


def _store_keychain_passphrase(passphrase: str) -> None:
    kr = _load_keyring()
    if kr is None:
        raise AuthError("OS Keychain is not available on this system.")
    kr.set_password(KEYRING_VAULT_SERVICE, KEYRING_VAULT_ACCOUNT, passphrase)


def _read_keychain_passphrase() -> str | None:
    kr = _load_keyring()
    if kr is None:
        return None
    try:
        return kr.get_password(KEYRING_VAULT_SERVICE, KEYRING_VAULT_ACCOUNT)
    except Exception:
        return None


def _clear_keychain_passphrase() -> None:
    kr = _load_keyring()
    if kr is None:
        return
    try:
        kr.delete_password(KEYRING_VAULT_SERVICE, KEYRING_VAULT_ACCOUNT)
    except Exception:
        pass


class AuthState:
    """In-memory runtime authentication & vault key state."""

    def __init__(self) -> None:
        self.session_token: str | None = (os.environ.get("TAXHUB_SESSION_TOKEN") or "").strip() or None
        self.unlocked: bool = True
        self.vault_key: bytes | None = None
        self.last_activity: float = time.monotonic()

    def reset_for_connection(self, conn: sqlite3.Connection) -> None:
        self.session_token = (os.environ.get("TAXHUB_SESSION_TOKEN") or "").strip() or None
        enabled = is_auth_enabled(conn)
        self.unlocked = not enabled
        self.vault_key = None
        self.last_activity = time.monotonic()

    def verify_session_token(self, presented: str | None) -> bool:
        if not self.session_token:
            return True
        if not presented:
            return False
        return hmac.compare_digest(presented.strip(), self.session_token)

    def touch(self) -> None:
        self.last_activity = time.monotonic()

    def lock(self) -> None:
        self.unlocked = False
        self.vault_key = None

    def check_idle_lock(self, conn: sqlite3.Connection) -> bool:
        """Auto-lock if idle timeout has elapsed. Returns True if currently locked."""
        if not is_auth_enabled(conn):
            self.unlocked = True
            return False
        if not self.unlocked:
            return True
        timeout_min = get_idle_timeout_minutes(conn)
        if timeout_min > 0 and (time.monotonic() - self.last_activity) >= timeout_min * 60:
            self.lock()
            return True
        return False


STATE = AuthState()


def is_auth_enabled(conn: sqlite3.Connection) -> bool:
    return connection.get_setting(conn, SETTING_AUTH_ENABLED) == "1"


def is_vault_encryption_enabled(conn: sqlite3.Connection) -> bool:
    return is_auth_enabled(conn) and connection.get_setting(conn, SETTING_VAULT_ENCRYPT) == "1"


def get_idle_timeout_minutes(conn: sqlite3.Connection) -> int:
    raw = connection.get_setting(conn, SETTING_IDLE_TIMEOUT)
    try:
        val = int(raw) if raw is not None else 15
        return max(0, val)
    except ValueError:
        return 15


def is_keychain_unlock_enabled(conn: sqlite3.Connection) -> bool:
    return connection.get_setting(conn, SETTING_KEYCHAIN_UNLOCK) == "1"


def get_vault_key() -> bytes | None:
    return STATE.vault_key if STATE.unlocked else None


def status(conn: sqlite3.Connection) -> dict:
    locked = STATE.check_idle_lock(conn)
    return {
        "auth_enabled": is_auth_enabled(conn),
        "locked": locked,
        "vault_encryption_enabled": is_vault_encryption_enabled(conn),
        "idle_timeout_minutes": get_idle_timeout_minutes(conn),
        "keychain_unlock_enabled": is_keychain_unlock_enabled(conn),
        "keyring_available": keyring_available(),
        "session_token_active": bool(STATE.session_token),
    }


def setup_auth(
    conn: sqlite3.Connection,
    passphrase: str,
    idle_timeout_minutes: int = 15,
    encrypt_vault: bool = False,
    keychain_unlock: bool = False,
) -> bytes:
    """Enable passphrase lock (and optional AES-256-GCM vault encryption). Returns active vault key."""
    if is_auth_enabled(conn):
        raise AuthError("App lock is already enabled. Use security settings to update it.")

    pw_hash = hash_passphrase(passphrase)
    vault_salt = base64.b64encode(py_secrets.token_bytes(16)).decode("ascii")
    vault_key = derive_vault_key(passphrase, vault_salt)

    if keychain_unlock:
        _store_keychain_passphrase(passphrase)
    else:
        _clear_keychain_passphrase()

    connection.set_setting(conn, SETTING_AUTH_HASH, pw_hash)
    connection.set_setting(conn, SETTING_VAULT_SALT, vault_salt)
    connection.set_setting(conn, SETTING_AUTH_ENABLED, "1")
    connection.set_setting(conn, SETTING_VAULT_ENCRYPT, "1" if encrypt_vault else "0")
    connection.set_setting(conn, SETTING_IDLE_TIMEOUT, str(max(0, int(idle_timeout_minutes))))
    connection.set_setting(conn, SETTING_KEYCHAIN_UNLOCK, "1" if keychain_unlock else "0")

    STATE.unlocked = True
    STATE.vault_key = vault_key
    STATE.touch()
    return vault_key


def unlock(conn: sqlite3.Connection, passphrase: str | None = None, use_keychain: bool = False) -> bool:
    """Unlock the app and derive the in-memory vault key."""
    if not is_auth_enabled(conn):
        STATE.unlocked = True
        return True

    candidate = passphrase or ""
    if use_keychain:
        if not is_keychain_unlock_enabled(conn):
            raise AuthError("OS Keychain quick-unlock is not enabled.")
        candidate = _read_keychain_passphrase() or ""
        if not candidate:
            raise AuthError("No saved unlock passphrase found in OS Keychain.")

    stored_hash = connection.get_setting(conn, SETTING_AUTH_HASH)
    if not verify_passphrase(candidate, stored_hash):
        raise AuthError("Incorrect passphrase.")

    vault_salt = connection.get_setting(conn, SETTING_VAULT_SALT)
    if vault_salt:
        STATE.vault_key = derive_vault_key(candidate, vault_salt)
    STATE.unlocked = True
    STATE.touch()
    return True


def lock() -> None:
    STATE.lock()


def update_settings(
    conn: sqlite3.Connection,
    current_passphrase: str,
    new_passphrase: str | None = None,
    idle_timeout_minutes: int | None = None,
    encrypt_vault: bool | None = None,
    keychain_unlock: bool | None = None,
    disable_auth: bool = False,
) -> dict:
    """Update security settings after verifying current_passphrase."""
    if not is_auth_enabled(conn):
        raise AuthError("App lock is not enabled.")

    stored_hash = connection.get_setting(conn, SETTING_AUTH_HASH)
    if not verify_passphrase(current_passphrase, stored_hash):
        raise AuthError("Current passphrase is incorrect.")

    vault_salt = connection.get_setting(conn, SETTING_VAULT_SALT)
    old_key = derive_vault_key(current_passphrase, vault_salt) if vault_salt else None
    active_passphrase = current_passphrase
    active_key = old_key
    rekey_needed = False

    if disable_auth:
        was_encrypted = is_vault_encryption_enabled(conn)
        connection.set_setting(conn, SETTING_AUTH_ENABLED, "0")
        connection.set_setting(conn, SETTING_VAULT_ENCRYPT, "0")
        connection.set_setting(conn, SETTING_KEYCHAIN_UNLOCK, "0")
        _clear_keychain_passphrase()
        STATE.unlocked = True
        STATE.vault_key = None
        return {
            "old_key": old_key,
            "new_key": None,
            "action": "decrypt_all" if was_encrypted else "none",
        }

    if new_passphrase:
        new_hash = hash_passphrase(new_passphrase)
        new_salt = base64.b64encode(py_secrets.token_bytes(16)).decode("ascii")
        new_key = derive_vault_key(new_passphrase, new_salt)
        connection.set_setting(conn, SETTING_AUTH_HASH, new_hash)
        connection.set_setting(conn, SETTING_VAULT_SALT, new_salt)
        active_passphrase = new_passphrase
        active_key = new_key
        rekey_needed = True

    if idle_timeout_minutes is not None:
        connection.set_setting(conn, SETTING_IDLE_TIMEOUT, str(max(0, int(idle_timeout_minutes))))

    if keychain_unlock is not None:
        if keychain_unlock:
            _store_keychain_passphrase(active_passphrase)
            connection.set_setting(conn, SETTING_KEYCHAIN_UNLOCK, "1")
        else:
            _clear_keychain_passphrase()
            connection.set_setting(conn, SETTING_KEYCHAIN_UNLOCK, "0")
    elif rekey_needed and is_keychain_unlock_enabled(conn):
        _store_keychain_passphrase(active_passphrase)

    was_encrypted = is_vault_encryption_enabled(conn)
    want_encrypted = was_encrypted if encrypt_vault is None else bool(encrypt_vault)
    connection.set_setting(conn, SETTING_VAULT_ENCRYPT, "1" if want_encrypted else "0")

    STATE.unlocked = True
    STATE.vault_key = active_key
    STATE.touch()

    action = "none"
    if not was_encrypted and want_encrypted:
        action = "encrypt_all"
    elif was_encrypted and not want_encrypted:
        action = "decrypt_all"
    elif was_encrypted and want_encrypted and rekey_needed:
        action = "rekey_all"

    return {"old_key": old_key, "new_key": active_key, "action": action}
