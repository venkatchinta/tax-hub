"""Exchange and wallet CSV parsers.

Every exchange invents its own shape, so each parser normalizes to one internal
event schema. Detection is by header signature — deterministic, no model calls.

Normalized event:
    occurred_at, kind, asset, quantity, usd_value, fee_usd,
    counter_asset, counter_quantity, income_kind, external_id
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from datetime import datetime, timezone

KINDS = {
    "buy", "sell", "trade", "transfer_in", "transfer_out",
    "income", "spend", "fiat_deposit", "fiat_withdrawal", "unknown",
}

FIAT = {"USD", "USDC", "USDT", "DAI"}  # USDC/USDT treated as assets, see note below
TRUE_FIAT = {"USD", "EUR", "GBP"}

INCOME_WORDS = {
    "staking": "staking", "stake": "staking", "reward": "staking",
    "interest": "interest", "inflation": "staking",
    "airdrop": "airdrop", "fork": "airdrop",
    "mining": "mining", "mined": "mining",
    "learning reward": "airdrop", "coinbase earn": "airdrop",
}


class CryptoParseError(ValueError):
    pass


# ---- helpers -----------------------------------------------------------

def _norm(header: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (header or "").lower())


def _num(raw) -> float | None:
    if raw is None:
        return None
    text = re.sub(r"[$,\s]", "", str(raw)).strip()
    if not text or text in {"-", "."}:
        return None
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()")
    try:
        value = float(text)
    except ValueError:
        return None
    return -value if negative else value


def _ts(raw: str) -> str | None:
    """Normalize any exchange timestamp to an ISO-8601 UTC string."""
    if not raw:
        return None
    text = str(raw).strip().replace("Z", "+00:00")
    formats = [
        "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M",
        "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y", "%Y-%m-%d",
    ]
    try:
        parsed = datetime.fromisoformat(text)
        return _to_utc(parsed)
    except ValueError:
        pass
    for fmt in formats:
        try:
            return _to_utc(datetime.strptime(text, fmt))
        except ValueError:
            continue
    return None


def _to_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _income_kind(text: str) -> str | None:
    lowered = (text or "").lower()
    for needle, kind in INCOME_WORDS.items():
        if needle in lowered:
            return kind
    return None


def dedupe_key(account: str, occurred_at: str, kind: str, asset: str, quantity: float, external_id: str | None) -> str:
    basis = external_id or f"{account}|{occurred_at}|{kind}|{asset}|{quantity:.10f}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:32]


def _event(**kwargs) -> dict:
    event = {
        "occurred_at": None, "kind": "unknown", "asset": "", "quantity": 0.0,
        "usd_value": None, "fee_usd": 0.0, "counter_asset": None,
        "counter_quantity": None, "income_kind": None, "external_id": None,
    }
    event.update(kwargs)
    return event


# ---- format detection --------------------------------------------------

def detect_format(headers: list[str]) -> str:
    normalized = {_norm(h) for h in headers}

    if {"transactiontype", "quantitytransacted"} & normalized and "asset" in normalized:
        return "coinbase"
    if {"txhash", "blockno"} & normalized or "unixtimestamp" in normalized:
        return "etherscan"
    if {"refid", "txid"} & normalized and "type" in normalized and "asset" in normalized:
        return "kraken"
    if "specification" in normalized or ("usdamountusd" in normalized and "type" in normalized):
        return "gemini"
    if (
        {"transactionkind", "nativeamountinusd"} <= normalized
        or {"timestamputc", "transactiondescription", "currency", "amount", "nativeamount"} <= normalized
    ):
        return "crypto_com"
    if {"activitydate", "transcode", "instrument"} <= normalized:
        return "robinhood"
    if {"date", "type", "asset", "quantity"} <= normalized:
        return "generic"
    raise CryptoParseError(
        "Unrecognized export format. Headers seen: " + ", ".join(headers)
    )


# ---- Coinbase ----------------------------------------------------------

def parse_coinbase(rows: list[dict]) -> list[dict]:
    """Coinbase and Coinbase Pro 'Transaction history' exports."""
    events = []
    for row in rows:
        get = lambda *names: _first(row, names)  # noqa: E731

        occurred = _ts(get("timestamp", "time", "created at"))
        raw_type = (get("transaction type", "type") or "").strip()
        asset = (get("asset", "currency") or "").upper().strip()
        quantity = _num(get("quantity transacted", "size", "amount"))
        subtotal = _num(get("subtotal", "usd subtotal"))
        total = _num(get("total (inclusive of fees and/or spread)", "total"))
        fee = _num(get("fees and/or spread", "fees", "fee")) or 0.0
        notes = get("notes") or ""
        counter = (get("price currency", "quote currency") or "USD").upper()

        if not occurred or not asset or quantity is None:
            continue

        lowered = raw_type.lower()
        income = _income_kind(raw_type) or _income_kind(notes)

        if income:
            kind, usd = "income", subtotal or total
        elif "convert" in lowered:
            kind, usd = "trade", subtotal or total
        elif lowered.startswith("buy") or lowered == "advanced trade buy":
            kind, usd = "buy", subtotal or total
        elif lowered.startswith("sell") or lowered == "advanced trade sell":
            kind, usd = "sell", subtotal or total
        elif "send" in lowered or "withdraw" in lowered:
            kind, usd = "transfer_out", subtotal
        elif "receive" in lowered or "deposit" in lowered:
            kind, usd = "transfer_in", subtotal
        elif "deposit" in lowered and asset in TRUE_FIAT:
            kind, usd = "fiat_deposit", subtotal
        else:
            kind, usd = "unknown", subtotal

        counter_asset, counter_quantity = None, None
        if kind == "trade":
            # "Converted 0.5 ETH to 12.3 SOL"
            match = re.search(r"to\s+([\d.]+)\s+([A-Z]{2,10})", notes, re.I)
            if match:
                counter_quantity = _num(match.group(1))
                counter_asset = match.group(2).upper()

        events.append(_event(
            occurred_at=occurred, kind=kind, asset=asset, quantity=abs(quantity),
            usd_value=abs(usd) if usd is not None else None, fee_usd=abs(fee),
            counter_asset=counter_asset, counter_quantity=counter_quantity,
            income_kind=income, external_id=get("id", "transaction id"),
        ))
    return events


# ---- Kraken ------------------------------------------------------------

def parse_kraken(rows: list[dict]) -> list[dict]:
    """Kraken ledgers export. Trades appear as paired debit/credit rows."""
    events = []
    for row in rows:
        get = lambda *names: _first(row, names)  # noqa: E731

        occurred = _ts(get("time"))
        raw_type = (get("type") or "").lower().strip()
        asset = _kraken_asset(get("asset") or "")
        amount = _num(get("amount"))
        fee = _num(get("fee")) or 0.0

        if not occurred or not asset or amount is None or amount == 0:
            continue

        if raw_type in ("staking", "earn", "reward"):
            kind, income = "income", "staking"
        elif raw_type == "deposit":
            kind, income = ("fiat_deposit" if asset in TRUE_FIAT else "transfer_in"), None
        elif raw_type == "withdrawal":
            kind, income = ("fiat_withdrawal" if asset in TRUE_FIAT else "transfer_out"), None
        elif raw_type in ("trade", "spend", "receive"):
            if asset in TRUE_FIAT:
                continue  # the fiat leg; the asset leg carries the event
            kind, income = ("buy" if amount > 0 else "sell"), None
        else:
            kind, income = "unknown", None

        events.append(_event(
            occurred_at=occurred, kind=kind, asset=asset, quantity=abs(amount),
            usd_value=None,  # Kraken ledgers omit USD value; prompted for later
            fee_usd=abs(fee), income_kind=income,
            external_id=get("txid", "refid"),
        ))
    return events


KRAKEN_ALIASES = {"XXBT": "BTC", "XBT": "BTC", "XETH": "ETH", "ZUSD": "USD", "XXDG": "DOGE"}


def _kraken_asset(raw: str) -> str:
    asset = raw.strip().upper().split(".")[0]  # strip .S staking suffix
    return KRAKEN_ALIASES.get(asset, asset)


# ---- Gemini ------------------------------------------------------------

def parse_gemini(rows: list[dict]) -> list[dict]:
    events = []
    for row in rows:
        get = lambda *names: _first(row, names)  # noqa: E731

        occurred = _ts(get("date", "time (utc)"))
        raw_type = (get("type") or "").lower().strip()
        symbol = (get("symbol") or "").upper()
        asset = symbol.replace("USD", "") or (get("asset") or "").upper()
        usd = _num(get("usd amount usd", "usd amount", "amount usd"))
        fee = _num(get("trading fee (usd)", "fee (usd)")) or 0.0

        quantity = None
        for header, value in row.items():
            if asset and _norm(header) == _norm(f"{asset} Amount {asset}"):
                quantity = _num(value)
                break
        if quantity is None:
            quantity = _num(get("amount", "quantity"))

        if not occurred or not asset or quantity is None:
            continue

        if raw_type in ("buy",):
            kind = "buy"
        elif raw_type in ("sell",):
            kind = "sell"
        elif raw_type in ("credit", "deposit"):
            kind = "transfer_in"
        elif raw_type in ("debit", "withdrawal"):
            kind = "transfer_out"
        elif "interest" in raw_type or "earn" in raw_type:
            kind = "income"
        else:
            kind = "unknown"

        events.append(_event(
            occurred_at=occurred, kind=kind, asset=asset, quantity=abs(quantity),
            usd_value=abs(usd) if usd is not None else None, fee_usd=abs(fee),
            income_kind="interest" if kind == "income" else None,
            external_id=get("trade id", "tx hash"),
        ))
    return events


# ---- Etherscan / on-chain ---------------------------------------------

def parse_etherscan(rows: list[dict]) -> list[dict]:
    """Etherscan-style wallet export. Direction comes from the from/to columns."""
    events = []
    for row in rows:
        get = lambda *names: _first(row, names)  # noqa: E731

        occurred = _ts(get("datetime (utc)", "date(utc)", "datetime"))
        if not occurred:
            unix = _num(get("unixtimestamp"))
            if unix:
                occurred = _to_utc(datetime.fromtimestamp(unix, tz=timezone.utc))
        if not occurred:
            continue

        value_in = _num(get("value_in(eth)", "value in(eth)", "valuein")) or 0.0
        value_out = _num(get("value_out(eth)", "value out(eth)", "valueout")) or 0.0
        asset = (get("tokensymbol", "token symbol") or "ETH").upper()
        usd = _num(get("historical $price/eth", "current value @ $/eth", "value usd"))
        fee = _num(get("txnfee(eth)", "txn fee(eth)")) or 0.0

        if value_in > 0:
            kind, quantity = "transfer_in", value_in
        elif value_out > 0:
            kind, quantity = "transfer_out", value_out
        else:
            token_value = _num(get("tokenvalue", "value"))
            if not token_value:
                continue
            kind, quantity = "transfer_in", abs(token_value)

        events.append(_event(
            occurred_at=occurred, kind=kind, asset=asset, quantity=abs(quantity),
            usd_value=usd, fee_usd=0.0 if fee is None else abs(fee) * (usd or 0),
            external_id=get("txhash", "transaction hash"),
        ))
    return events


# ---- Crypto.com --------------------------------------------------------

# Internal wallet/staking vault shuffles inside the same Crypto.com account
# are neither disposals nor external transfers.
CRYPTO_COM_INTERNAL_KINDS = {
    "crypto_earn_program_created",
    "crypto_earn_program_withdraw",
    "lockup_lock",
    "lockup_unlock",
    "lockup_upgrade",
    "supercharger_deposit",
    "supercharger_withdrawal",
    "viban_card_top_up",
}


def parse_crypto_com(rows: list[dict]) -> list[dict]:
    """Crypto.com App transaction history CSV export."""
    events = []
    for row in rows:
        get = lambda *names: _first(row, names)  # noqa: E731

        occurred = _ts(get("timestamp (utc)", "timestamp", "time"))
        raw_kind = (get("transaction kind", "kind") or "").lower().strip()
        desc = (get("transaction description", "description") or "").strip()
        currency = (get("currency") or "").upper().strip()
        amount = _num(get("amount"))
        to_currency = (get("to currency") or "").upper().strip() or None
        to_amount = _num(get("to amount"))
        native_currency = (get("native currency") or "USD").upper().strip()
        native_usd = _num(get("native amount (in usd)"))
        if native_usd is None and native_currency == "USD":
            native_usd = _num(get("native amount"))
        tx_hash = get("transaction hash", "tx hash")

        if not occurred or not currency or amount is None:
            continue
        if raw_kind in CRYPTO_COM_INTERNAL_KINDS:
            continue

        asset = currency
        quantity = abs(amount)
        counter_asset, counter_quantity, income_kind = None, None, None
        usd = abs(native_usd) if native_usd is not None else None

        if raw_kind in ("viban_deposit", "fiat_deposit"):
            kind = "fiat_deposit"
        elif raw_kind in ("viban_withdrawal", "fiat_withdrawal"):
            kind = "fiat_withdrawal"
        elif raw_kind in ("crypto_earn_interest_paid", "earn_interest"):
            kind, income_kind = "income", "interest"
        elif raw_kind in (
            "mco_stake_reward",
            "staking_reward",
            "supercharger_reward_to_app_credited",
            "finance.dpos.staking.reward",
        ):
            kind, income_kind = "income", "staking"
        elif raw_kind in (
            "referral_bonus",
            "referral_gift",
            "airdrop",
            "campaign_reward",
            "rewards_platform_deposit_credited",
        ):
            kind, income_kind = "income", "airdrop"
        elif raw_kind in ("referral_card_cashback", "reimbursement"):
            # Purchase rebates establish cost basis at FMV without overstating ordinary income.
            kind = "buy"
        elif raw_kind in ("crypto_purchase", "recurring_buy_order", "viban_purchase", "crypto_viban_purchase"):
            kind = "buy"
            if currency in TRUE_FIAT and to_currency and to_amount is not None:
                asset, quantity = to_currency, abs(to_amount)
        elif raw_kind in ("crypto_viban_exchange", "crypto_sale", "crypto_to_fiat"):
            kind = "sell"
            if currency in TRUE_FIAT and to_currency and to_amount is not None:
                asset, quantity = to_currency, abs(to_amount)
        elif raw_kind in ("crypto_exchange", "crypto_swap") or (
            to_currency and currency not in TRUE_FIAT and to_currency not in TRUE_FIAT and to_amount is not None
        ):
            if to_currency and to_currency not in TRUE_FIAT and to_amount is not None:
                kind = "trade"
                counter_asset = to_currency
                counter_quantity = abs(to_amount)
            elif to_currency in TRUE_FIAT:
                kind = "sell"
            else:
                kind = "buy" if amount > 0 else "sell"
        elif raw_kind in ("crypto_payment", "card_top_up") and currency not in TRUE_FIAT:
            kind = "spend"
        elif raw_kind == "crypto_deposit":
            kind = "transfer_in"
        elif raw_kind == "crypto_withdrawal":
            kind = "transfer_out"
        elif raw_kind == "crypto_transfer":
            kind = "transfer_in" if amount > 0 else "transfer_out"
        else:
            inferred_income = _income_kind(raw_kind) or _income_kind(desc)
            if inferred_income:
                kind, income_kind = "income", inferred_income
            else:
                kind = "unknown"

        events.append(_event(
            occurred_at=occurred,
            kind=kind,
            asset=asset,
            quantity=quantity,
            usd_value=usd,
            fee_usd=0.0,
            counter_asset=counter_asset,
            counter_quantity=counter_quantity,
            income_kind=income_kind,
            external_id=tx_hash,
        ))
    return events


# ---- Robinhood ---------------------------------------------------------

def parse_robinhood(rows: list[dict]) -> list[dict]:
    """Robinhood Account Activity CSV export (crypto trades, transfers, staking, ACH)."""
    events = []
    for row in rows:
        get = lambda *names: _first(row, names)  # noqa: E731

        occurred = _ts(get("activity date", "process date", "settle date"))
        if not occurred:
            continue  # skips blank rows and trailing Robinhood disclaimer lines

        code = (get("trans code", "transaction code") or "").strip()
        code_upper = code.upper()
        desc = (get("description") or "").strip()
        instrument = (get("instrument") or "").upper().strip()
        quantity = _num(get("quantity"))
        price = _num(get("price"))
        amount = _num(get("amount"))

        income_kind = None
        if code_upper in ("ACH", "RTP", "WIRE", "XENT"):
            if amount is None or amount == 0:
                continue
            kind = "fiat_deposit" if amount > 0 else "fiat_withdrawal"
            asset = "USD"
            qty = abs(amount)
            usd = abs(amount)
        elif code_upper in ("BUY", "BTO"):
            if not instrument or quantity is None:
                continue
            kind, asset, qty = "buy", instrument, abs(quantity)
            usd = abs(amount) if amount is not None else (
                round(qty * abs(price), 2) if price is not None else None
            )
        elif code_upper in ("SELL", "STC"):
            if not instrument or quantity is None:
                continue
            kind, asset, qty = "sell", instrument, abs(quantity)
            usd = abs(amount) if amount is not None else (
                round(qty * abs(price), 2) if price is not None else None
            )
        elif code_upper in ("CDEP", "REC", "RECEIVE", "CRYPTO TRANSFER IN"):
            if not instrument or quantity is None:
                continue
            kind, asset, qty = "transfer_in", instrument, abs(quantity)
            usd = abs(amount) if amount is not None else (
                round(qty * abs(price), 2) if price is not None else None
            )
        elif code_upper in ("CWTH", "SENT", "SEND", "CRYPTO TRANSFER OUT"):
            if not instrument or quantity is None:
                continue
            kind, asset, qty = "transfer_out", instrument, abs(quantity)
            usd = abs(amount) if amount is not None else (
                round(qty * abs(price), 2) if price is not None else None
            )
        elif code_upper in ("STAK", "STAKING", "REWARD", "INT", "CDIV", "DIV") or _income_kind(desc):
            inferred = _income_kind(code) or _income_kind(desc)
            if code_upper == "INT":
                income_kind = "interest"
            elif code_upper in ("STAK", "STAKING", "REWARD"):
                income_kind = "staking"
            else:
                income_kind = inferred or "interest"
            kind = "income"
            asset = instrument or "USD"
            if quantity is not None and quantity != 0:
                qty = abs(quantity)
            elif amount is not None and amount != 0:
                qty = abs(amount)
            else:
                continue
            usd = abs(amount) if amount is not None else (
                round(qty * abs(price), 2) if price is not None else None
            )
        else:
            if not instrument or quantity is None:
                continue
            kind, asset, qty = "unknown", instrument, abs(quantity)
            usd = abs(amount) if amount is not None else None

        events.append(_event(
            occurred_at=occurred,
            kind=kind,
            asset=asset,
            quantity=qty,
            usd_value=usd,
            fee_usd=0.0,
            income_kind=income_kind,
            external_id=None,
        ))
    return events


# ---- Generic -----------------------------------------------------------

def parse_generic(rows: list[dict]) -> list[dict]:
    """Fallback: date, type, asset, quantity, and optionally usd_value."""
    events = []
    for row in rows:
        get = lambda *names: _first(row, names)  # noqa: E731

        occurred = _ts(get("date", "timestamp", "time"))
        raw_type = (get("type", "kind") or "").lower().strip().replace(" ", "_")
        asset = (get("asset", "currency", "symbol") or "").upper().strip()
        quantity = _num(get("quantity", "amount"))
        usd = _num(get("usd_value", "usd value", "value", "proceeds", "cost"))
        fee = _num(get("fee", "fee_usd")) or 0.0

        if not occurred or not asset or quantity is None:
            continue

        kind = raw_type if raw_type in KINDS else "unknown"
        income = _income_kind(raw_type)
        if income:
            kind = "income"

        events.append(_event(
            occurred_at=occurred, kind=kind, asset=asset, quantity=abs(quantity),
            usd_value=abs(usd) if usd is not None else None, fee_usd=abs(fee),
            counter_asset=(get("counter_asset", "to_asset") or None),
            counter_quantity=_num(get("counter_quantity", "to_quantity")),
            income_kind=income, external_id=get("id", "txid", "tx_hash"),
        ))
    return events


PARSERS = {
    "coinbase": parse_coinbase,
    "kraken": parse_kraken,
    "gemini": parse_gemini,
    "etherscan": parse_etherscan,
    "crypto_com": parse_crypto_com,
    "robinhood": parse_robinhood,
    "generic": parse_generic,
}


def _first(row: dict, names: tuple[str, ...]) -> str | None:
    """Look up a value by any of several header spellings."""
    normalized = {_norm(k): v for k, v in row.items()}
    for name in names:
        value = normalized.get(_norm(name))
        if value not in (None, ""):
            return value
    return None


def parse(content: str, fmt: str | None = None) -> tuple[list[dict], str]:
    """Parse an export into normalized events. Returns (events, format)."""
    text = content.lstrip("\ufeff")

    # Some exchanges prepend disclaimer lines before the real header.
    lines = text.splitlines()
    start = 0
    for i, line in enumerate(lines[:12]):
        if line.count(",") >= 3:
            start = i
            break
    text = "\n".join(lines[start:])

    reader = csv.DictReader(io.StringIO(text))
    headers = [h for h in (reader.fieldnames or []) if h]
    if not headers:
        raise CryptoParseError("This file has no header row.")

    fmt = fmt or detect_format(headers)
    if fmt not in PARSERS:
        raise CryptoParseError(f"Unknown format: {fmt}")

    rows = list(reader)
    events = PARSERS[fmt](rows)
    return events, fmt
