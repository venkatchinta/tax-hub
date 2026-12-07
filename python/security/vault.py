"""AES-256-GCM at-rest file encryption for stored tax documents and receipts.

File format:
    b"THV1" (4 bytes magic) || 12-byte random nonce || AES-256-GCM ciphertext + 16-byte tag

Files without the THV1 magic header are treated as plain unencrypted files, so
toggling vault encryption on or off works cleanly without touching database rows.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

log = logging.getLogger(__name__)

VAULT_MAGIC = b"THV1"
NONCE_LEN = 12


class VaultError(RuntimeError):
    """Base error for encrypted vault file operations."""


class VaultLockedError(VaultError):
    """Raised when attempting to read an encrypted file while the vault is locked."""


class VaultDecryptError(VaultError):
    """Raised when decryption fails (wrong key or tampered file)."""


def is_encrypted_bytes(data: bytes) -> bool:
    return len(data) >= len(VAULT_MAGIC) + NONCE_LEN + 16 and data[: len(VAULT_MAGIC)] == VAULT_MAGIC


def is_encrypted_file(path: Path) -> bool:
    if not path.exists() or not path.is_file():
        return False
    try:
        with path.open("rb") as f:
            return f.read(len(VAULT_MAGIC)) == VAULT_MAGIC
    except OSError:
        return False


def encrypt_bytes(data: bytes, key: bytes) -> bytes:
    if is_encrypted_bytes(data):
        return data
    if not key or len(key) != 32:
        raise VaultLockedError("A 256-bit unlocked vault key is required for encryption.")
    nonce = os.urandom(NONCE_LEN)
    ct = AESGCM(key).encrypt(nonce, data, VAULT_MAGIC)
    return VAULT_MAGIC + nonce + ct


def decrypt_bytes(data: bytes, key: bytes | None) -> bytes:
    if not is_encrypted_bytes(data):
        return data
    if not key or len(key) != 32:
        raise VaultLockedError("Vault is locked. Unlock Tax Document Hub to access encrypted files.")
    nonce = data[len(VAULT_MAGIC) : len(VAULT_MAGIC) + NONCE_LEN]
    ct = data[len(VAULT_MAGIC) + NONCE_LEN :]
    try:
        return AESGCM(key).decrypt(nonce, ct, VAULT_MAGIC)
    except Exception as exc:
        raise VaultDecryptError("Could not decrypt vault file (invalid key or corrupted file).") from exc


def _atomic_write(path: Path, payload: bytes) -> None:
    tmp_fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".thv_tmp_")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def encrypt_file(path: Path, key: bytes) -> bool:
    """Encrypt a file in place atomically. Returns True if modified, False if already encrypted."""
    if not path.exists() or not path.is_file():
        return False
    raw = path.read_bytes()
    if is_encrypted_bytes(raw):
        return False
    _atomic_write(path, encrypt_bytes(raw, key))
    return True


def decrypt_file(path: Path, key: bytes) -> bool:
    """Decrypt a file in place atomically. Returns True if modified, False if already plain."""
    if not path.exists() or not path.is_file():
        return False
    raw = path.read_bytes()
    if not is_encrypted_bytes(raw):
        return False
    _atomic_write(path, decrypt_bytes(raw, key))
    return True


def rekey_file(path: Path, old_key: bytes, new_key: bytes) -> bool:
    if not path.exists() or not path.is_file():
        return False
    raw = path.read_bytes()
    if not is_encrypted_bytes(raw):
        return False
    plain = decrypt_bytes(raw, old_key)
    _atomic_write(path, encrypt_bytes(plain, new_key))
    return True


def read_file_bytes(path: Path, key: bytes | None) -> bytes:
    raw = path.read_bytes()
    return decrypt_bytes(raw, key) if is_encrypted_bytes(raw) else raw


@contextmanager
def decrypted_temp_copy(path: Path, key: bytes | None):
    """Yield a readable file path (original if unencrypted, or a temporary decrypted copy)."""
    if not is_encrypted_file(path):
        yield path
        return
    plain = read_file_bytes(path, key)
    fd, tmp_name = tempfile.mkstemp(suffix=path.suffix or ".bin", prefix="thv_read_")
    tmp_path = Path(tmp_name)
    try:
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "wb") as f:
            f.write(plain)
        yield tmp_path
    finally:
        tmp_path.unlink(missing_ok=True)


def _tracked_file_paths(conn: sqlite3.Connection) -> list[Path]:
    paths: list[Path] = []
    seen: set[str] = set()
    for sql in (
        "SELECT file_path AS p FROM documents WHERE file_path IS NOT NULL",
        "SELECT file_path AS p FROM receipts WHERE file_path IS NOT NULL",
    ):
        try:
            for row in conn.execute(sql):
                p = row["p"]
                if p and p not in seen:
                    seen.add(p)
                    paths.append(Path(p))
        except sqlite3.OperationalError:
            pass
    return paths


def migrate_tracked_files(
    conn: sqlite3.Connection,
    action: str,
    old_key: bytes | None = None,
    new_key: bytes | None = None,
) -> dict:
    """Bulk encrypt, decrypt, or rekey all stored documents and receipts."""
    if action == "none":
        return {"action": "none", "processed": 0, "skipped": 0, "errors": 0}

    processed, skipped, errors = 0, 0, 0
    for path in _tracked_file_paths(conn):
        if not path.exists():
            skipped += 1
            continue
        try:
            if action == "encrypt_all" and new_key:
                changed = encrypt_file(path, new_key)
            elif action == "decrypt_all" and old_key:
                changed = decrypt_file(path, old_key)
            elif action == "rekey_all" and old_key and new_key:
                changed = rekey_file(path, old_key, new_key)
            else:
                changed = False
            if changed:
                processed += 1
            else:
                skipped += 1
        except Exception as exc:
            log.warning("vault migration failed for %s: %s", path.name, exc)
            errors += 1

    return {"action": action, "processed": processed, "skipped": skipped, "errors": errors}
