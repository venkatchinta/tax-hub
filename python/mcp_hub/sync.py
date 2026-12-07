"""Preview-before-import YTD synchronization from MCP connectors into monthly_ytd_snapshots."""
from __future__ import annotations

import re
import sqlite3
from datetime import date

import forecast as forecast_engine
from mcp_hub.client import MCPClientError, call_tool, probe_connector
from mcp_hub.config import MCPConnector

MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def preview_ytd_import(
    connector: MCPConnector,
    tax_year: int,
    month: str | None = None,
    timeout: float = 15.0,
) -> dict:
    """Query an MCP server's standard YTD tools and build a preview snapshot without writing to SQLite."""
    probe = probe_connector(connector, timeout=timeout)
    if not probe["reachable"]:
        raise MCPClientError(probe["error"] or f"MCP connector '{connector.name}' is unreachable.")

    tool_names = set(probe["supported_standard_tools"])
    if not (tool_names & {"fetch_ytd_pnl", "fetch_dividends_interest"}):
        raise MCPClientError(
            f"Connector '{connector.name}' does not expose 'fetch_ytd_pnl' or 'fetch_dividends_interest'."
        )

    args: dict = {"tax_year": int(tax_year)}
    if month:
        args["month"] = month.strip()

    pnl_data: dict = {}
    div_data: dict = {}
    statements: list[dict] = []
    tools_called: list[str] = []
    warnings: list[str] = []

    if "fetch_ytd_pnl" in tool_names:
        pnl_data = call_tool(connector, "fetch_ytd_pnl", args, timeout=timeout)
        tools_called.append("fetch_ytd_pnl")
        warnings.extend(pnl_data.get("warnings") or [])

    if "fetch_dividends_interest" in tool_names:
        div_data = call_tool(connector, "fetch_dividends_interest", args, timeout=timeout)
        tools_called.append("fetch_dividends_interest")
        warnings.extend(div_data.get("warnings") or [])

    if "fetch_statements" in tool_names:
        stmt_res = call_tool(connector, "fetch_statements", args, timeout=timeout)
        tools_called.append("fetch_statements")
        raw_stmts = stmt_res.get("statements") or stmt_res.get("items") or []
        if isinstance(raw_stmts, list):
            statements = raw_stmts

    resolved_month = (
        (month or "").strip()
        or str(pnl_data.get("month") or div_data.get("month") or "").strip()
        or (f"{tax_year}-{min(12, date.today().month):02d}" if tax_year == date.today().year else f"{tax_year}-12")
    )
    if not MONTH_RE.match(resolved_month):
        resolved_month = f"{tax_year}-12"

    preview_snapshot = {
        "month": resolved_month,
        "country_code": (pnl_data.get("country_code") or connector.country_code or "US").upper(),
        "source_type": "mcp",
        "source_label": (connector.source_label or connector.name).strip(),
        "wages_ytd": round(float(pnl_data.get("wages_ytd") or 0.0), 2),
        "federal_withheld_ytd": round(float(pnl_data.get("federal_withheld_ytd") or div_data.get("federal_withheld_ytd") or 0.0), 2),
        "state_withheld_ytd": round(float(pnl_data.get("state_withheld_ytd") or 0.0), 2),
        "pre_tax_retirement_ytd": round(float(pnl_data.get("pre_tax_retirement_ytd") or 0.0), 2),
        "hsa_ytd": round(float(pnl_data.get("hsa_ytd") or 0.0), 2),
        "st_gain_loss_ytd": round(float(pnl_data.get("st_gain_loss_ytd") or 0.0), 2),
        "lt_gain_loss_ytd": round(float(pnl_data.get("lt_gain_loss_ytd") or 0.0), 2),
        "ordinary_dividends_ytd": round(
            float(div_data.get("ordinary_dividends_ytd") or pnl_data.get("ordinary_dividends_ytd") or 0.0),
            2,
        ),
        "qualified_dividends_ytd": round(
            float(div_data.get("qualified_dividends_ytd") or pnl_data.get("qualified_dividends_ytd") or 0.0),
            2,
        ),
        "interest_ytd": round(
            float(div_data.get("interest_ytd") or pnl_data.get("interest_ytd") or 0.0),
            2,
        ),
        "other_income_ytd": round(
            float(div_data.get("other_income_ytd") or pnl_data.get("other_income_ytd") or 0.0),
            2,
        ),
        "foreign_tax_paid_ytd": round(
            float(div_data.get("foreign_tax_paid_ytd") or pnl_data.get("foreign_tax_paid_ytd") or 0.0),
            2,
        ),
        "unrealized_gain_loss": (
            round(float(pnl_data["unrealized_gain_loss"]), 2)
            if pnl_data.get("unrealized_gain_loss") is not None
            else None
        ),
        "notes": f"Previewed via MCP connector '{connector.name}' ({', '.join(tools_called)})",
    }

    return {
        "connector_id": connector.id,
        "connector_name": connector.name,
        "tax_year": int(tax_year),
        "preview_snapshot": preview_snapshot,
        "statements": statements,
        "tools_called": tools_called,
        "warnings": warnings,
        "committed": False,
    }


def commit_ytd_import(
    conn: sqlite3.Connection,
    tax_year: int,
    snapshot_payload: dict,
) -> dict:
    """Persist an explicitly confirmed MCP preview snapshot into monthly_ytd_snapshots."""
    payload = {**(snapshot_payload or {}), "source_type": "mcp"}
    saved = forecast_engine.upsert_ytd_snapshot(conn, int(tax_year), payload)
    return {"committed": True, "snapshot": saved}
