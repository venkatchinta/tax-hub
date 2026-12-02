"""Unit tests for scripts/privacy_check.py."""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import privacy_check as pc  # noqa: E402


def test_allows_synthetic_fixtures_and_code():
    assert pc.check_path("fixtures/synthetic/w2_acme_2025.pdf") == []
    assert pc.check_path("fixtures/synthetic/chase_card_2025.csv") == []
    assert pc.check_path("python/server.py") == []
    assert pc.check_path("README.md") == []
    assert pc.check_path(".env.example") == []


def test_blocks_real_data_extensions_and_paths():
    assert pc.check_path("docs/2025_return.pdf")
    assert pc.check_path("exports/bank.csv")
    assert pc.check_path("my_return.tax2025")
    assert pc.check_path("scans/w2.png")
    assert pc.check_path("local-data/notes.md")
    assert pc.check_path("private/summary.json")
    assert pc.check_path("app.db")
    assert pc.check_path(".env")
    assert pc.check_path("AGENTS.md")
    assert pc.check_path(".agents/hooks.json")


def test_detects_ssn_ein_ip_pin_bank_and_secrets():
    fake_ssn = "-".join(["123", "45", "6789"])
    fake_ein = "-".join(["81", "9876543"])
    fake_pin = "IRS IP PIN: " + "".join(["654", "321"])
    fake_bank = "Routing Number: " + "".join(["0210", "00021"])
    fake_key = "-----BEGIN " + "PRIVATE KEY-----"

    assert any(v.rule == "ssn-detected" for v in pc.check_text("README.md", f"tin={fake_ssn}"))
    assert any(v.rule == "ein-detected" for v in pc.check_text("README.md", f"ein={fake_ein}"))
    assert any(v.rule == "ip-pin-detected" for v in pc.check_text("README.md", fake_pin))
    assert any(v.rule == "bank-number-detected" for v in pc.check_text("README.md", fake_bank))
    assert any(v.rule == "secret-detected" for v in pc.check_text("README.md", fake_key))


def test_allows_known_synthetic_ein_only_in_tests():
    synthetic_ein = "-".join(["45", "1234567"])
    assert pc.check_text("python/tests/test_sample.py", f'ein = "{synthetic_ein}"') == []
    assert any(v.rule == "ein-detected" for v in pc.check_text("README.md", f"ein={synthetic_ein}"))


def test_local_blocklist_catches_custom_terms_without_leaking_token():
    patterns = [("local-blocklist", re.compile(re.escape("secret-family-llc"), re.IGNORECASE))]
    violations = pc.check_text("docs/notes.md", "Owned by Secret-Family-LLC", patterns)
    assert len(violations) == 1
    assert violations[0].rule == "local-blocklist"
    assert "Secret-Family-LLC" not in violations[0].detail
