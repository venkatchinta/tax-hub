"""Tests for local authentication, sidecar session bearer token, and AES-256-GCM encrypted vault."""
from __future__ import annotations

import json
import sys
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

import checklist as checklist_builder
from db import connection, repository as repo
from models.profile import TaxProfile
from output import package
from security import auth, vault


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


# ---- scrypt passphrase & AES-256-GCM vault primitives ------------------

def test_scrypt_hashing_and_verification():
    with pytest.raises(auth.AuthError):
        auth.hash_passphrase("short")

    hashed = auth.hash_passphrase("synthetic-passphrase-123")
    assert hashed.startswith("scrypt$")
    assert auth.verify_passphrase("synthetic-passphrase-123", hashed) is True
    assert auth.verify_passphrase("wrong-passphrase-123", hashed) is False


def test_aes256_gcm_vault_roundtrip_rekey_and_temp_copy(tmp_path):
    key1 = auth.derive_vault_key("synthetic-passphrase-123", "AAAAAQAAAAEAAAABAAAAAQ==")
    key2 = auth.derive_vault_key("updated-passphrase-456", "AAAAAgAAAAIAAAACAAAAAg==")

    plain_pdf = b"%PDF-1.4\nSynthetic W-2 test payload\n%%EOF\n"
    enc = vault.encrypt_bytes(plain_pdf, key1)
    assert enc.startswith(vault.VAULT_MAGIC)
    assert enc != plain_pdf
    # Encrypting already encrypted bytes is idempotent.
    assert vault.encrypt_bytes(enc, key1) == enc
    assert vault.decrypt_bytes(enc, key1) == plain_pdf

    with pytest.raises(vault.VaultLockedError):
        vault.decrypt_bytes(enc, None)
    with pytest.raises(vault.VaultDecryptError):
        vault.decrypt_bytes(enc, key2)

    file_path = tmp_path / "sample.pdf"
    file_path.write_bytes(plain_pdf)
    assert vault.encrypt_file(file_path, key1) is True
    assert vault.is_encrypted_file(file_path) is True
    assert vault.encrypt_file(file_path, key1) is False  # idempotent

    # Temp decrypted copy exists only inside context manager
    temp_seen = None
    with vault.decrypted_temp_copy(file_path, key1) as readable:
        temp_seen = readable
        assert readable != file_path
        assert readable.read_bytes() == plain_pdf
    assert temp_seen is not None and not temp_seen.exists()

    # Rekey & decrypt back
    assert vault.rekey_file(file_path, key1, key2) is True
    assert vault.read_file_bytes(file_path, key2) == plain_pdf
    assert vault.decrypt_file(file_path, key2) is True
    assert vault.is_encrypted_file(file_path) is False
    assert file_path.read_bytes() == plain_pdf


# ---- FastAPI middleware, session token, lock/unlock, and bundle zip ----

def test_auth_lifecycle_session_token_vault_encryption_and_package(tmp_path, monkeypatch):
    import server

    monkeypatch.setenv("TAXHUB_SESSION_TOKEN", "synthetic-session-token-999")
    server.startup(tmp_path)

    # Seed a tax year + synthetic filed PDF on disk before enabling auth/vault.
    repo.upsert_tax_year(server.conn, 2025, TaxProfile())
    repo.replace_checklist(server.conn, 2025, checklist_builder.build(TaxProfile()))
    doc_dir = tmp_path / "years" / "2025" / "01_Income"
    doc_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = doc_dir / "W2_Acme_2025.pdf"
    plain_pdf = b"%PDF-1.4\nSynthetic Test W-2 Document\n%%EOF\n"
    pdf_path.write_bytes(plain_pdf)

    doc_id = repo.insert_document(
        server.conn,
        tax_year=2025,
        file_path=str(pdf_path),
        file_hash="hash_vault_doc_1",
        original_filename="W2_Acme_2025.pdf",
        doc_type="W-2",
        source="Acme",
        status="verified",
        extracted_json=json.dumps({"wages_box1": 100000.0}),
        verified_at="2026-02-01T00:00:00",
    )

    client = TestClient(server.app)
    hdr = {"Authorization": "Bearer synthetic-session-token-999"}

    # 1. /health stays accessible without token; protected routes reject missing/wrong token with 401.
    assert client.get("/health").status_code == 200
    assert client.get("/years").status_code == 401
    assert client.get("/years", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/years", headers=hdr).status_code == 200

    # 2. Setup passphrase + enable AES-256-GCM vault -> existing PDF on disk is encrypted!
    setup = client.post(
        "/auth/setup",
        headers=hdr,
        json={
            "passphrase": "synthetic-vault-pass",
            "idle_timeout_minutes": 15,
            "encrypt_vault": True,
            "keychain_unlock": False,
        },
    )
    assert setup.status_code == 200
    assert setup.json()["status"]["auth_enabled"] is True
    assert setup.json()["status"]["vault_encryption_enabled"] is True
    assert setup.json()["migration"]["processed"] == 1
    assert pdf_path.read_bytes().startswith(vault.VAULT_MAGIC)

    # While unlocked, file endpoint serves decrypted bytes transparent to UI & package zip works!
    served = client.get(f"/documents/{doc_id}/file?token=synthetic-session-token-999")
    assert served.status_code == 200
    assert served.content == plain_pdf

    pkg = package.generate(server.conn, tmp_path, 2025, export_anyway=True)
    zip_entry = next(f for f in pkg["files"] if f["name"].startswith("source_documents_"))
    with zipfile.ZipFile(zip_entry["path"], "r") as zf:
        bundled = [zf.read(name) for name in zf.namelist() if name.endswith("W2_Acme_2025.pdf")]
        assert bundled == [plain_pdf]

    # 3. Locking clears in-memory key and blocks data/file endpoints with 423 Locked.
    locked = client.post("/auth/lock", headers=hdr)
    assert locked.status_code == 200
    assert locked.json()["status"]["locked"] is True
    assert auth.get_vault_key() is None
    assert client.get("/years", headers=hdr).status_code == 423
    assert client.get(f"/documents/{doc_id}/file", headers=hdr).status_code == 423
    assert client.get("/health").json()["status"] == "locked"

    # 4. Wrong passphrase returns 401; correct passphrase unlocks and restores 200.
    bad_unlock = client.post("/auth/unlock", headers=hdr, json={"passphrase": "wrong-password"})
    assert bad_unlock.status_code == 401
    good_unlock = client.post("/auth/unlock", headers=hdr, json={"passphrase": "synthetic-vault-pass"})
    assert good_unlock.status_code == 200
    assert good_unlock.json()["status"]["locked"] is False
    assert client.get("/years", headers=hdr).status_code == 200

    # 5. Idle auto-lock triggers automatically when inactivity exceeds timeout.
    auth.STATE.last_activity = time.monotonic() - (16 * 60)
    assert client.get("/years", headers=hdr).status_code == 423
    assert client.post("/auth/unlock", headers=hdr, json={"passphrase": "synthetic-vault-pass"}).status_code == 200

    # 6. Changing passphrase rekeys encrypted PDF on disk.
    rekey = client.put(
        "/auth/settings",
        headers=hdr,
        json={
            "current_passphrase": "synthetic-vault-pass",
            "new_passphrase": "rotated-vault-pass",
            "encrypt_vault": True,
        },
    )
    assert rekey.status_code == 200
    assert rekey.json()["migration"]["action"] == "rekey_all"
    assert rekey.json()["migration"]["processed"] == 1
    assert client.get(f"/documents/{doc_id}/file", headers=hdr).content == plain_pdf

    # 7. Disabling auth decrypts files cleanly back to plain PDF on disk.
    disabled = client.put(
        "/auth/settings",
        headers=hdr,
        json={"current_passphrase": "rotated-vault-pass", "disable_auth": True},
    )
    assert disabled.status_code == 200
    assert disabled.json()["status"]["auth_enabled"] is False
    assert disabled.json()["migration"]["action"] == "decrypt_all"
    assert pdf_path.read_bytes() == plain_pdf
