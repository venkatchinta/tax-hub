#!/usr/bin/env python3
"""Starter read-only local stdio MCP server for Tax Document Hub.

Exposes the standard preview-before-import YTD P&L contract:
  - fetch_ytd_pnl
  - fetch_dividends_interest
  - fetch_statements

Usage:
  python scripts/mcp_broker_template.py --demo
  python scripts/mcp_broker_template.py --csv-dir C:/path/to/local/broker-csvs
  python scripts/mcp_broker_template.py --csv-file C:/path/to/robinhood.csv
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from datetime import datetime
from pathlib import Path

PYTHON_DIR = Path(__file__).resolve().parent.parent / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from crypto import parsers as crypto_parsers  # noqa: E402

PROTOCOL_VERSION = "2024-11-05"

TOOL_DEFINITIONS = [
    {
        "name": "fetch_ytd_pnl",
        "description": "Compute read-only YTD short-term and long-term realized capital gains from local CSV exports or demo data.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tax_year": {"type": "integer", "description": "Target tax year (e.g. 2025 or 2026)"},
                "month": {"type": "string", "description": "Optional YYYY-MM cutoff month"},
            },
            "required": ["tax_year"],
        },
    },
    {
        "name": "fetch_dividends_interest",
        "description": "Aggregate YTD ordinary/qualified dividends and interest income.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tax_year": {"type": "integer"},
                "month": {"type": "string"},
            },
            "required": ["tax_year"],
        },
    },
    {
        "name": "fetch_statements",
        "description": "List available local CSV or statement files inspected by this server.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tax_year": {"type": "integer"},
            },
        },
    },
]


def _robinhood_dividend_keys(content: str) -> set[tuple[str, str, float]]:
    text = content.lstrip("\ufeff")
    lines = text.splitlines()
    start = 0
    for i, line in enumerate(lines[:12]):
        if line.count(",") >= 3:
            start = i
            break
    reader = csv.DictReader(io.StringIO("\n".join(lines[start:])))
    keys: set[tuple[str, str, float]] = set()
    for row in reader:
        code = (crypto_parsers._first(row, ("trans code", "transaction code")) or "").strip().upper()
        if code not in ("CDIV", "DIV"):
            continue
        occurred = crypto_parsers._ts(
            crypto_parsers._first(row, ("activity date", "process date", "settle date")) or ""
        )
        instrument = (crypto_parsers._first(row, ("instrument",)) or "USD").upper().strip()
        amount = crypto_parsers._num(crypto_parsers._first(row, ("amount",)))
        if occurred and amount is not None:
            keys.add((occurred, instrument, round(abs(amount), 2)))
    return keys


class BrokerDataProvider:
    def __init__(self, csv_files: list[Path], demo: bool = False, source_label: str = "Local Broker MCP") -> None:
        self.csv_files = csv_files
        self.demo = demo
        self.source_label = source_label

    def compute(self, tax_year: int, month: str | None = None) -> dict:
        if self.demo:
            target_month = month or f"{tax_year}-06"
            return {
                "month": target_month,
                "source_label": self.source_label,
                "st_gain_loss_ytd": 1250.0,
                "lt_gain_loss_ytd": 3400.0,
                "ordinary_dividends_ytd": 420.0,
                "qualified_dividends_ytd": 310.0,
                "interest_ytd": 185.0,
                "other_income_ytd": 0.0,
                "unrealized_gain_loss": 2150.0,
                "warnings": ["Synthetic demo dataset (--demo mode). Point --csv-dir at local CSV exports for real figures."],
                "statements": [
                    {"filename": "synthetic_demo_ytd.csv", "format": "demo", "events": 0},
                ],
            }

        all_events: list[dict] = []
        div_keys: set[tuple[str, str, float]] = set()
        statements: list[dict] = []
        warnings: list[str] = []

        for path in self.csv_files:
            if not path.exists():
                warnings.append(f"Missing CSV file: {path.name}")
                continue
            content = path.read_text(encoding="utf-8", errors="replace")
            try:
                events, fmt = crypto_parsers.parse(content)
            except Exception as exc:
                warnings.append(f"Skipped {path.name}: {exc}")
                continue
            all_events.extend(events)
            if fmt == "robinhood":
                div_keys |= _robinhood_dividend_keys(content)
            statements.append({"filename": path.name, "format": fmt, "events": len(events)})

        prefix = f"{tax_year}-"
        in_year_months = sorted({
            ev["occurred_at"][:7]
            for ev in all_events
            if ev.get("occurred_at") and ev["occurred_at"].startswith(prefix)
        })
        target_month = (month or "").strip() or (in_year_months[-1] if in_year_months else f"{tax_year}-12")

        sortable = [ev for ev in all_events if ev.get("occurred_at")]
        sortable.sort(key=lambda e: e["occurred_at"])

        lots: dict[str, list[dict]] = {}
        st_gain = 0.0
        lt_gain = 0.0
        dividends = 0.0
        interest = 0.0
        other_income = 0.0

        for ev in sortable:
            ev_month = ev["occurred_at"][:7]
            if ev_month > target_month:
                continue
            asset = (ev.get("asset") or "").upper()
            qty = float(ev.get("quantity") or 0.0)
            usd = ev.get("usd_value")
            fee = float(ev.get("fee_usd") or 0.0)
            dt = datetime.fromisoformat(ev["occurred_at"])
            kind = ev.get("kind")

            if kind == "buy" and asset and qty > 0:
                total_cost = float(usd) + fee if usd is not None else fee
                lots.setdefault(asset, []).append({
                    "acquired": dt,
                    "qty": qty,
                    "unit_cost": total_cost / qty if qty > 0 else 0.0,
                })
            elif kind == "sell" and asset and qty > 0:
                proceeds = max(0.0, (float(usd) if usd is not None else 0.0) - fee)
                unit_proceeds = proceeds / qty if qty > 0 else 0.0
                in_target = ev_month.startswith(prefix)
                rem = qty
                asset_lots = lots.get(asset, [])
                while rem > 1e-9 and asset_lots:
                    lot = asset_lots[0]
                    take = min(rem, lot["qty"])
                    lot["qty"] -= take
                    rem -= take
                    if lot["qty"] <= 1e-9:
                        asset_lots.pop(0)
                    if in_target:
                        gain = (unit_proceeds - lot["unit_cost"]) * take
                        if (dt - lot["acquired"]).days > 365:
                            lt_gain += gain
                        else:
                            st_gain += gain
                if rem > 1e-6 and in_target:
                    warnings.append(f"Unmatched sale of {rem:g} {asset} in {ev_month} (excluded from gain).")
            elif kind == "income" and ev_month.startswith(prefix):
                val = float(usd if usd is not None else qty)
                key = (ev["occurred_at"], asset, round(abs(val), 2))
                if key in div_keys:
                    dividends += val
                elif ev.get("income_kind") == "interest":
                    interest += val
                else:
                    other_income += val

        return {
            "month": target_month,
            "source_label": self.source_label,
            "st_gain_loss_ytd": round(st_gain, 2),
            "lt_gain_loss_ytd": round(lt_gain, 2),
            "ordinary_dividends_ytd": round(dividends, 2),
            "qualified_dividends_ytd": 0.0,
            "interest_ytd": round(interest, 2),
            "other_income_ytd": round(other_income, 2),
            "unrealized_gain_loss": None,
            "warnings": warnings,
            "statements": statements,
        }


def _handle_request(msg: dict, provider: BrokerDataProvider) -> dict | None:
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    if method == "notifications/initialized" or req_id is None:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "taxhub-local-broker-mcp", "version": "1.0.0"},
            },
        }

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFINITIONS}}

    if method == "tools/call":
        tool_name = params.get("name")
        args = params.get("arguments") or {}
        tax_year = int(args.get("tax_year") or datetime.now().year)
        month = args.get("month")
        computed = provider.compute(tax_year, month=month)

        if tool_name == "fetch_ytd_pnl":
            payload = {
                "month": computed["month"],
                "st_gain_loss_ytd": computed["st_gain_loss_ytd"],
                "lt_gain_loss_ytd": computed["lt_gain_loss_ytd"],
                "unrealized_gain_loss": computed["unrealized_gain_loss"],
                "warnings": computed["warnings"],
            }
        elif tool_name == "fetch_dividends_interest":
            payload = {
                "month": computed["month"],
                "ordinary_dividends_ytd": computed["ordinary_dividends_ytd"],
                "qualified_dividends_ytd": computed["qualified_dividends_ytd"],
                "interest_ytd": computed["interest_ytd"],
                "other_income_ytd": computed["other_income_ytd"],
            }
        elif tool_name == "fetch_statements":
            payload = {"statements": computed["statements"]}
        else:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"content": [{"type": "text", "text": json.dumps(payload)}]},
        }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Tax Document Hub local stdio broker MCP server.")
    parser.add_argument("--csv-dir", help="Local directory of read-only broker CSV files")
    parser.add_argument("--csv-file", action="append", default=[], help="Specific local CSV file path")
    parser.add_argument("--demo", action="store_true", help="Serve synthetic demo YTD P&L figures")
    parser.add_argument("--source-label", default="Local Broker MCP", help="Display label for imported snapshots")
    args = parser.parse_args()

    csv_files: list[Path] = [Path(p) for p in args.csv_file]
    if args.csv_dir:
        d = Path(args.csv_dir)
        if d.is_dir():
            csv_files.extend(sorted(d.glob("*.csv")))

    provider = BrokerDataProvider(csv_files=csv_files, demo=args.demo, source_label=args.source_label)

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        response = _handle_request(msg, provider)
        if response is not None:
            sys.stdout.write(json.dumps(response) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
