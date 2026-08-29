"""Milestone 3 acceptance tests.

Nothing here touches a model — the crypto path is deterministic by design, so
these tests assert exact dollar figures.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from crypto import form8949, ledger, parsers
from crypto.basis import holding_term, holdings, rebuild, summary
from db import connection, repository as repo
from models.profile import TaxProfile

COINBASE_CSV = """Timestamp,Transaction Type,Asset,Quantity Transacted,Spot Price Currency,Subtotal,Total (inclusive of fees and/or spread),Fees and/or Spread,Notes
2024-03-15T14:22:11Z,Buy,BTC,0.5,USD,20000.00,20100.00,100.00,Bought 0.5 BTC
2025-02-10T09:00:00Z,Buy,BTC,0.5,USD,45000.00,45150.00,150.00,Bought 0.5 BTC
2025-08-20T16:45:00Z,Sell,BTC,0.75,USD,60000.00,59900.00,100.00,Sold 0.75 BTC
2025-05-01T12:00:00Z,Staking Income,ETH,1.2,USD,3600.00,3600.00,0.00,Staking reward
"""

TRANSFER_OUT_CSV = """Timestamp,Transaction Type,Asset,Quantity Transacted,Subtotal,Fees and/or Spread,Notes
2025-06-01T10:00:00Z,Send,ETH,5.0,15000.00,0.00,Sent to wallet
"""

TRANSFER_IN_CSV = """date,type,asset,quantity,usd_value
2025-06-01T11:30:00Z,transfer_in,ETH,4.99,14970.00
"""

KRAKEN_CSV = """txid,refid,time,type,subtype,aclass,asset,amount,fee,balance
L1,R1,2025-01-15 10:00:00,trade,,currency,XXBT,0.25,0.0001,0.25
L2,R1,2025-01-15 10:00:00,trade,,currency,ZUSD,-10000.00,0,0
L3,R2,2025-03-20 08:00:00,staking,,currency,ETH.S,0.05,0,0.05
"""

GENERIC_CSV = """date,type,asset,quantity,usd_value,counter_asset,counter_quantity
2024-01-10T00:00:00Z,buy,ETH,10,20000.00,,
2025-07-15T00:00:00Z,trade,ETH,4,12000.00,SOL,80
2025-09-01T00:00:00Z,sell,SOL,80,16000.00,,
"""


@pytest.fixture()
def env(tmp_path):
    conn = connection.connect(tmp_path / "app.db")
    connection.migrate(conn)
    repo.upsert_tax_year(conn, 2024, TaxProfile())
    repo.upsert_tax_year(conn, 2025, TaxProfile(has_crypto=True, crypto_exchanges=["Coinbase"]))
    accounts = ledger.ensure_accounts(conn, 2025, ["Coinbase", "Ledger Wallet"])
    yield conn, tmp_path / "data", {a["label"]: a["id"] for a in accounts}
    conn.close()


# ---- migration ---------------------------------------------------------

def test_m3_tables_exist_and_migration_is_idempotent(env):
    conn, _, _ = env
    version = connection.current_version(conn)
    assert version >= 3
    assert connection.migrate(conn) == version

    names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table in ("crypto_accounts", "crypto_transactions", "crypto_lots",
                  "crypto_disposals", "crypto_disposal_lots"):
        assert table in names


def test_m2_data_survives_the_m3_migration(tmp_path):
    conn = connection.connect(tmp_path / "old.db")
    from db.connection import MIGRATIONS_DIR

    for name in ("001_initial.sql", "002_rental_expenses.sql"):
        conn.executescript((MIGRATIONS_DIR / name).read_text())
    conn.commit()
    repo.upsert_tax_year(conn, 2025, TaxProfile())
    conn.execute(
        "INSERT INTO transactions(tax_year, transaction_date, amount, description, category) "
        "VALUES (2025, '2025-04-01', 100.0, 'KEEP ME', 'repairs')"
    )
    conn.commit()
    assert connection.current_version(conn) == 2

    assert connection.migrate(conn) >= 3
    assert conn.execute(
        "SELECT COUNT(*) c FROM transactions WHERE description = 'KEEP ME'"
    ).fetchone()["c"] == 1
    conn.close()


# ---- parsers -----------------------------------------------------------

def test_detects_each_format():
    assert parsers.detect_format(["Timestamp", "Transaction Type", "Asset", "Quantity Transacted"]) == "coinbase"
    assert parsers.detect_format(["txid", "refid", "time", "type", "asset", "amount"]) == "kraken"
    assert parsers.detect_format(["Txhash", "Blockno", "DateTime (UTC)", "Value_IN(ETH)"]) == "etherscan"
    assert parsers.detect_format(["date", "type", "asset", "quantity"]) == "generic"


def test_unknown_format_is_a_clear_error():
    with pytest.raises(parsers.CryptoParseError, match="Unrecognized"):
        parsers.detect_format(["foo", "bar"])


def test_coinbase_parsing():
    events, fmt = parsers.parse(COINBASE_CSV)
    assert fmt == "coinbase"
    assert len(events) == 4

    by_kind = {e["kind"] for e in events}
    assert by_kind == {"buy", "sell", "income"}

    sale = next(e for e in events if e["kind"] == "sell")
    assert sale["asset"] == "BTC"
    assert sale["quantity"] == 0.75
    assert sale["usd_value"] == 60000.00
    assert sale["fee_usd"] == 100.00

    staking = next(e for e in events if e["kind"] == "income")
    assert staking["income_kind"] == "staking"
    assert staking["asset"] == "ETH"


def test_kraken_asset_aliases_and_fiat_legs():
    events, fmt = parsers.parse(KRAKEN_CSV)
    assert fmt == "kraken"
    # The ZUSD leg of the trade is dropped; the BTC leg carries the event.
    assets = {e["asset"] for e in events}
    assert "BTC" in assets      # XXBT normalized
    assert "ETH" in assets      # ETH.S staking suffix stripped
    assert "USD" not in assets


def test_kraken_staking_becomes_income():
    events, _ = parsers.parse(KRAKEN_CSV)
    staking = next(e for e in events if e["asset"] == "ETH")
    assert staking["kind"] == "income"
    assert staking["income_kind"] == "staking"


def test_timestamps_normalize_to_utc():
    assert parsers._ts("2025-08-20T16:45:00Z").startswith("2025-08-20T16:45:00")
    assert parsers._ts("2025-01-15 10:00:00").startswith("2025-01-15T10:00:00")
    assert parsers._ts("08/20/2025").startswith("2025-08-20")
    assert parsers._ts("nonsense") is None


def test_dedupe_key_prefers_the_exchange_id():
    a = parsers.dedupe_key("Coinbase", "2025-01-01T00:00:00+00:00", "buy", "BTC", 1.0, "abc123")
    b = parsers.dedupe_key("Kraken", "2099-01-01T00:00:00+00:00", "sell", "ETH", 9.0, "abc123")
    assert a == b  # same exchange id is the same event


# ---- import ------------------------------------------------------------

def test_import_and_dedupe(env):
    conn, data_root, accounts = env
    first = ledger.import_csv(
        conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "coinbase.csv"
    )
    assert first["imported"] == 4

    second = ledger.import_csv(
        conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "coinbase_again.csv"
    )
    assert second["imported"] == 0
    assert second["skipped"] == 4


def test_prior_year_buys_are_kept_under_their_own_year(env):
    """A 2024 purchase carries the basis for a 2025 sale. It must not be dropped."""
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "cb.csv")

    assert ledger.list_transactions(conn, 2024)["total"] == 1
    assert ledger.list_transactions(conn, 2025)["total"] == 3


def test_csv_is_archived(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "cb.csv")
    assert (data_root / "years" / "2025" / "05_Other" / "Crypto" / "Coinbase" / "cb.csv").exists()


# ---- transfer matching -------------------------------------------------

def test_matched_transfer_is_not_a_taxable_event(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], TRANSFER_OUT_CSV, "out.csv")
    result = ledger.import_csv(
        conn, data_root, 2025, accounts["Ledger Wallet"], TRANSFER_IN_CSV, "in.csv"
    )
    assert result["transfers_matched"] == 1

    rebuild(conn, 2025)
    assert conn.execute(
        "SELECT COUNT(*) c FROM crypto_disposals WHERE tax_year = 2025"
    ).fetchone()["c"] == 0


def test_network_fee_shrinkage_still_matches(env):
    """5.0 ETH out, 4.99 in — the difference is gas, not a sale."""
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], TRANSFER_OUT_CSV, "out.csv")
    ledger.import_csv(conn, data_root, 2025, accounts["Ledger Wallet"], TRANSFER_IN_CSV, "in.csv")
    assert ledger.unmatched_transfers(conn, 2025) == []


def test_transfer_outside_the_window_is_not_matched(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], TRANSFER_OUT_CSV, "out.csv")
    late = "date,type,asset,quantity,usd_value\n2025-06-30T11:30:00Z,transfer_in,ETH,4.99,14970.00\n"
    ledger.import_csv(conn, data_root, 2025, accounts["Ledger Wallet"], late, "late.csv")
    assert len(ledger.unmatched_transfers(conn, 2025)) == 2


def test_transfer_to_the_same_account_is_not_a_transfer(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], TRANSFER_OUT_CSV, "out.csv")
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], TRANSFER_IN_CSV, "in.csv")
    assert len(ledger.unmatched_transfers(conn, 2025)) == 2


def test_manual_transfer_linking(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], TRANSFER_OUT_CSV, "out.csv")
    late = "date,type,asset,quantity,usd_value\n2025-06-30T11:30:00Z,transfer_in,ETH,4.99,14970.00\n"
    ledger.import_csv(conn, data_root, 2025, accounts["Ledger Wallet"], late, "late.csv")

    unmatched = ledger.unmatched_transfers(conn, 2025)
    out = next(t for t in unmatched if t["kind"] == "transfer_out")
    incoming = next(t for t in unmatched if t["kind"] == "transfer_in")

    ledger.link_transfer(conn, out["id"], incoming["id"])
    assert ledger.unmatched_transfers(conn, 2025) == []


def test_linking_mismatched_assets_is_rejected(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], TRANSFER_OUT_CSV, "out.csv")
    btc_in = "date,type,asset,quantity,usd_value\n2025-06-01T11:30:00Z,transfer_in,BTC,0.5,30000\n"
    ledger.import_csv(conn, data_root, 2025, accounts["Ledger Wallet"], btc_in, "btc.csv")

    unmatched = ledger.unmatched_transfers(conn, 2025)
    out = next(t for t in unmatched if t["kind"] == "transfer_out")
    incoming = next(t for t in unmatched if t["kind"] == "transfer_in")
    with pytest.raises(ValueError, match="same asset"):
        ledger.link_transfer(conn, out["id"], incoming["id"])


# ---- holding period ----------------------------------------------------

def test_holding_term_boundaries():
    assert holding_term("2024-01-01T00:00:00", "2024-12-31T00:00:00") == "short"
    assert holding_term("2024-01-01T00:00:00", "2025-01-01T00:00:00") == "short"  # exactly a year
    assert holding_term("2024-01-01T00:00:00", "2025-01-02T00:00:00") == "long"


# ---- FIFO cost basis ---------------------------------------------------

def test_fifo_consumes_the_oldest_lot_first(env):
    """0.5 BTC bought in 2024 at 20100, 0.5 in 2025 at 45150, then 0.75 sold.

    FIFO takes all of the 2024 lot (long term) and half of the 2025 lot (short).
    """
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "cb.csv")

    rebuild(conn, 2024)   # establishes the prior-year lot
    result = rebuild(conn, 2025)
    assert result["method"] == "fifo"

    disposals = {
        d["term"]: dict(d)
        for d in conn.execute("SELECT * FROM crypto_disposals WHERE tax_year = 2025")
    }
    assert set(disposals) == {"short", "long"}

    # Sale: 60000 proceeds less 100 fee = 59900, split by quantity.
    long_leg = disposals["long"]
    assert long_leg["quantity"] == pytest.approx(0.5)
    assert long_leg["cost_basis_usd"] == pytest.approx(20100.00)   # 20000 + 100 fee
    assert long_leg["proceeds_usd"] == pytest.approx(59900 * (0.5 / 0.75), abs=0.01)

    short_leg = disposals["short"]
    assert short_leg["quantity"] == pytest.approx(0.25)
    assert short_leg["cost_basis_usd"] == pytest.approx(45150 / 2, abs=0.01)


def test_gain_equals_proceeds_minus_basis(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "cb.csv")
    rebuild(conn, 2024)
    rebuild(conn, 2025)

    for d in conn.execute("SELECT * FROM crypto_disposals WHERE tax_year = 2025"):
        assert d["gain_loss_usd"] == pytest.approx(d["proceeds_usd"] - d["cost_basis_usd"], abs=0.01)


def test_rebuild_is_idempotent(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "cb.csv")
    rebuild(conn, 2024)

    first = summary(conn, 2025) if not rebuild(conn, 2025) else summary(conn, 2025)
    rebuild(conn, 2024)
    rebuild(conn, 2025)
    second = summary(conn, 2025)
    assert first["total_gain_loss"] == second["total_gain_loss"]
    assert conn.execute(
        "SELECT COUNT(*) c FROM crypto_disposals WHERE tax_year = 2025"
    ).fetchone()["c"] == 2


def test_trade_is_a_sale_plus_a_purchase(env):
    """Trading 4 ETH for 80 SOL disposes of the ETH and opens a SOL lot at the
    same USD value. Selling the SOL later must use that basis."""
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], GENERIC_CSV, "generic.csv")
    rebuild(conn, 2024)
    rebuild(conn, 2025)

    disposals = [dict(d) for d in conn.execute(
        "SELECT * FROM crypto_disposals WHERE tax_year = 2025 ORDER BY disposed_at"
    )]
    assert len(disposals) == 2

    eth_leg = disposals[0]
    assert eth_leg["asset"] == "ETH"
    assert eth_leg["proceeds_usd"] == pytest.approx(12000.00)
    assert eth_leg["cost_basis_usd"] == pytest.approx(8000.00)   # 4 of 10 ETH at 20000
    assert eth_leg["term"] == "long"                             # held from Jan 2024

    sol_leg = disposals[1]
    assert sol_leg["asset"] == "SOL"
    assert sol_leg["cost_basis_usd"] == pytest.approx(12000.00)  # basis carried from the trade
    assert sol_leg["gain_loss_usd"] == pytest.approx(4000.00)
    assert sol_leg["term"] == "short"                            # acquired at the trade


def test_income_creates_a_lot_at_fair_market_value(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "cb.csv")
    rebuild(conn, 2025)

    lot = conn.execute(
        "SELECT * FROM crypto_lots WHERE asset = 'ETH' AND origin = 'income'"
    ).fetchone()
    assert lot is not None
    assert lot["cost_basis_usd"] == pytest.approx(3600.00)
    assert lot["remaining_quantity"] == pytest.approx(1.2)


def test_selling_more_than_you_hold_warns_and_uses_zero_basis(env):
    conn, data_root, accounts = env
    orphan = "date,type,asset,quantity,usd_value\n2025-04-01T00:00:00Z,sell,DOGE,1000,500.00\n"
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], orphan, "orphan.csv")
    result = rebuild(conn, 2025)

    assert any("is accounted for" in w for w in result["warnings"])
    disposal = conn.execute("SELECT * FROM crypto_disposals WHERE asset = 'DOGE'").fetchone()
    assert disposal["cost_basis_usd"] == pytest.approx(0.0)
    assert disposal["gain_loss_usd"] == pytest.approx(500.00)


def test_missing_usd_value_is_flagged_not_guessed(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], KRAKEN_CSV, "kraken.csv")
    result = rebuild(conn, 2025)

    assert any("No USD value" in w for w in result["warnings"])
    assert summary(conn, 2025)["needs_price"] > 0
    assert summary(conn, 2025)["ready"] is False


def test_specific_identification_picks_the_highest_basis(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "cb.csv")
    rebuild(conn, 2024)

    fifo = rebuild(conn, 2025, "fifo") and summary(conn, 2025)["total_gain_loss"]
    rebuild(conn, 2024)
    specid = rebuild(conn, 2025, "specid") and summary(conn, 2025)["total_gain_loss"]

    # Taking the expensive 2025 lot first leaves a smaller gain.
    assert specid < fifo


def test_unknown_method_rejected(env):
    conn, _, _ = env
    with pytest.raises(Exception, match="Unknown cost basis method"):
        rebuild(conn, 2025, "lifo")


# ---- summary and holdings ---------------------------------------------

def test_summary_totals(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "cb.csv")
    rebuild(conn, 2024)
    rebuild(conn, 2025)

    totals = summary(conn, 2025)
    assert totals["short_term"]["count"] == 1
    assert totals["long_term"]["count"] == 1
    assert totals["income_total"] == pytest.approx(3600.00)
    assert totals["income"][0]["kind"] == "staking"


def test_holdings_reflect_what_is_left(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "cb.csv")
    rebuild(conn, 2024)
    rebuild(conn, 2025)

    remaining = {h["asset"]: h for h in holdings(conn, 2025)}
    assert remaining["BTC"]["quantity"] == pytest.approx(0.25)   # 1.0 bought, 0.75 sold
    assert remaining["ETH"]["quantity"] == pytest.approx(1.2)    # staking, never sold


# ---- Form 8949 ---------------------------------------------------------

def test_form_8949_rows_split_by_lot(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "cb.csv")
    rebuild(conn, 2024)
    rebuild(conn, 2025)

    short = form8949.rows_for_term(conn, 2025, "short")
    long = form8949.rows_for_term(conn, 2025, "long")
    assert len(short) == 1 and len(long) == 1

    row = long[0]
    assert row["Description"] == "0.5 BTC"
    assert row["Date Acquired"] == "03/15/2024"
    assert row["Date Sold"] == "08/20/2025"
    assert float(row["Gain/Loss"]) == pytest.approx(
        float(row["Proceeds"]) - float(row["Cost Basis"]), abs=0.01
    )


def test_income_rows_go_to_schedule_1_not_8949(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "cb.csv")
    rebuild(conn, 2024)
    rebuild(conn, 2025)

    income = form8949.income_rows(conn, 2025)
    assert len(income) == 1
    assert income[0]["Type"] == "staking"
    assert income[0]["USD Value"] == "3600.00"

    # The staking receipt itself is not a disposal.
    all_8949 = form8949.rows_for_term(conn, 2025, "short") + form8949.rows_for_term(conn, 2025, "long")
    assert not any("ETH" in r["Description"] for r in all_8949)


def test_generate_writes_three_files(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "cb.csv")
    rebuild(conn, 2024)
    rebuild(conn, 2025)

    result = form8949.generate(conn, data_root, 2025)
    assert len(result["files"]) == 3
    for entry in result["files"]:
        assert Path(entry["path"]).exists()

    short_csv = Path(
        next(f["path"] for f in result["files"] if f["term"] == "short")
    ).read_text()
    assert short_csv.startswith("Description,Date Acquired,Date Sold,Proceeds,Cost Basis,Gain/Loss")


def test_export_warns_about_unreviewed_transactions(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "cb.csv")
    rebuild(conn, 2024)
    rebuild(conn, 2025)

    result = form8949.generate(conn, data_root, 2025)
    assert any("not been reviewed" in w for w in result["warnings"])

    ids = [t["id"] for t in ledger.list_transactions(conn, 2025)["transactions"]]
    ledger.verify_bulk(conn, ids)
    assert not any("not been reviewed" in w for w in form8949.generate(conn, data_root, 2025)["warnings"])


# ---- manual reclassification ------------------------------------------

def test_manual_reclassification_clears_the_price_flag(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], KRAKEN_CSV, "kraken.csv")
    rebuild(conn, 2025)

    flagged = ledger.list_transactions(conn, 2025, needs_price=True)["transactions"]
    assert flagged

    updated = ledger.update_transaction(conn, flagged[0]["id"], usd_value=10000.0)
    assert updated["needs_price"] == 0
    assert updated["usd_value"] == 10000.0


def test_unknown_kind_is_rejected(env):
    conn, data_root, accounts = env
    ledger.import_csv(conn, data_root, 2025, accounts["Coinbase"], COINBASE_CSV, "cb.csv")
    txn_id = ledger.list_transactions(conn, 2025)["transactions"][0]["id"]
    with pytest.raises(ValueError, match="Unknown transaction type"):
        ledger.update_transaction(conn, txn_id, kind="yolo")
