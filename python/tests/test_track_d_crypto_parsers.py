"""Track D tests: Crypto.com and Robinhood CSV parsers, fixtures, and end-to-end basis."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from crypto import ledger, parsers
from crypto.basis import rebuild, summary as basis_summary
from db import connection, repository as repo
from models.profile import TaxProfile

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "synthetic"


def test_crypto_com_fixture_auto_detects_and_parses_all_kinds():
    content = (FIXTURES / "crypto_com_2025.csv").read_text(encoding="utf-8")
    events, fmt = parsers.parse(content)
    assert fmt == "crypto_com"

    # Internal lockup_lock row is skipped -> 8 normalized events from 9 CSV rows.
    assert len(events) == 8
    by_kind = {}
    for ev in events:
        by_kind.setdefault(ev["kind"], []).append(ev)

    assert len(by_kind["fiat_deposit"]) == 1
    assert by_kind["fiat_deposit"][0]["asset"] == "USD"

    # viban_purchase (USD -> BTC) extracts BTC leg + cashback buy establishes CRO basis
    buys = {e["asset"]: e for e in by_kind["buy"]}
    assert buys["BTC"]["quantity"] == 0.5
    assert buys["BTC"]["usd_value"] == 20000.0
    assert buys["CRO"]["quantity"] == 10.0

    # crypto_exchange (BTC -> ETH) captures both sides of the swap
    trade = by_kind["trade"][0]
    assert trade["asset"] == "BTC"
    assert trade["quantity"] == 0.1
    assert trade["counter_asset"] == "ETH"
    assert trade["counter_quantity"] == 2.0
    assert trade["usd_value"] == 6000.0

    # earn interest -> ordinary income
    inc = by_kind["income"][0]
    assert inc["asset"] == "ETH"
    assert inc["income_kind"] == "interest"
    assert inc["usd_value"] == 150.0

    # withdrawal -> transfer_out with tx hash
    out = by_kind["transfer_out"][0]
    assert out["asset"] == "ETH"
    assert out["quantity"] == 1.0
    assert out["external_id"] == "0xsyntheticcdc001"

    # viban_exchange -> sell BTC for USD
    sell = by_kind["sell"][0]
    assert sell["asset"] == "BTC"
    assert sell["quantity"] == 0.2
    assert sell["usd_value"] == 14000.0

    # crypto_payment -> spend disposal
    spend = by_kind["spend"][0]
    assert spend["asset"] == "USDC"
    assert spend["usd_value"] == 250.0


def test_robinhood_fixture_auto_detects_and_parses_all_kinds():
    content = (FIXTURES / "robinhood_2025.csv").read_text(encoding="utf-8")
    events, fmt = parsers.parse(content)
    assert fmt == "robinhood"

    # Blank line + trailing disclaimer line are cleanly skipped -> 5 events.
    assert len(events) == 5
    kinds = [e["kind"] for e in events]
    assert kinds == ["fiat_deposit", "buy", "transfer_in", "income", "sell"]

    buy = events[1]
    assert buy["asset"] == "BTC"
    assert buy["quantity"] == 0.2
    assert buy["usd_value"] == 8000.0  # parenthesized ($8,000.00) normalized to +8000

    xfer = events[2]
    assert xfer["asset"] == "ETH"
    assert xfer["quantity"] == 0.998
    assert xfer["usd_value"] == round(0.998 * 3200.0, 2)

    inc = events[3]
    assert inc["asset"] == "ETH"
    assert inc["income_kind"] == "staking"
    assert inc["usd_value"] == 80.0

    sell = events[4]
    assert sell["asset"] == "BTC"
    assert sell["quantity"] == 0.2
    assert sell["usd_value"] == 13000.0


def test_cross_exchange_transfer_matching_and_fifo_basis(tmp_path):
    """Importing Crypto.com + Robinhood matches the ETH transfer and computes FIFO gains."""
    conn = connection.connect(tmp_path / "track_d.db")
    connection.migrate(conn)
    try:
        repo.upsert_tax_year(conn, 2024, TaxProfile())
        repo.upsert_tax_year(conn, 2025, TaxProfile(has_crypto=True, crypto_exchanges=["Crypto.com", "Robinhood"]))
        accounts = {
            a["label"]: a["id"]
            for a in ledger.ensure_accounts(conn, 2025, ["Crypto.com", "Robinhood"])
        }

        cdc_csv = (FIXTURES / "crypto_com_2025.csv").read_text(encoding="utf-8")
        rh_csv = (FIXTURES / "robinhood_2025.csv").read_text(encoding="utf-8")

        r1 = ledger.import_csv(conn, tmp_path, 2025, accounts["Crypto.com"], cdc_csv, "crypto_com_2025.csv")
        r2 = ledger.import_csv(conn, tmp_path, 2025, accounts["Robinhood"], rh_csv, "robinhood_2025.csv")
        assert r1["format"] == "crypto_com"
        assert r2["format"] == "robinhood"

        # 1.0 ETH withdrawal from Crypto.com pairs with 0.998 ETH deposit at Robinhood (0.2% gas diff).
        assert r2["transfers_matched"] == 1
        assert ledger.unmatched_transfers(conn, 2025) == []

        # Rebuild 2024 lots first, then 2025 disposals.
        rebuild(conn, 2024, "fifo")
        rebuild(conn, 2025, "fifo")
        totals = basis_summary(conn, 2025)

        # Long-term BTC disposals:
        # 1) 0.1 BTC trade (basis $4,000 from 2024-02-11, proceeds $6,000 -> +$2,000 LT)
        # 2) 0.2 BTC Crypto.com sell (basis $8,000, proceeds $14,000 -> +$6,000 LT)
        # 3) 0.2 BTC Robinhood sell (basis $8,000 from 2024-01-16, proceeds $13,000 -> +$5,000 LT)
        assert totals["long_term"]["count"] == 3
        assert round(totals["long_term"]["gain_loss"], 2) == 13000.0
        # Ordinary crypto income: $150 ETH earn interest + $80 ETH staking = $230.
        assert round(totals["income_total"], 2) == 230.0
    finally:
        conn.close()


def test_existing_formats_still_auto_detect():
    assert parsers.detect_format(
        ["Timestamp", "Transaction Type", "Asset", "Quantity Transacted", "Subtotal"]
    ) == "coinbase"
    assert parsers.detect_format(["txid", "refid", "time", "type", "asset", "amount"]) == "kraken"
    assert parsers.detect_format(["Date", "Time (UTC)", "Type", "Symbol", "Specification", "USD Amount USD"]) == "gemini"
    assert parsers.detect_format(["Txhash", "Blockno", "UnixTimestamp", "DateTime (UTC)"]) == "etherscan"
    assert parsers.detect_format(["date", "type", "asset", "quantity", "usd_value"]) == "generic"
