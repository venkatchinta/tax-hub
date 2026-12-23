"""Curated directory of local templates and marketplace MCP plugins useful for Tax Document Hub."""
from __future__ import annotations

import sys
from pathlib import Path


def _template_script_path() -> str:
    return str((Path(__file__).resolve().parent.parent.parent / "scripts" / "mcp_broker_template.py").resolve())


def get_marketplace_catalog() -> list[dict]:
    """Return curated local MCP templates and verified Antigravity Marketplace integrations."""
    is_frozen = bool(getattr(sys, "frozen", False))
    py_exe = sys.executable or "python"
    starter_args = ["--mcp-broker-stdio", "--demo"] if is_frozen else [_template_script_path(), "--demo"]
    starter_notes = (
        "Replace --demo with --csv-dir <your-local-csv-folder> to read real exports locally "
        "(runs directly through the bundled Tax Document Hub sidecar)."
        if is_frozen
        else "Replace --demo with --csv-dir <your-local-csv-folder> to read real exports locally."
    )

    return [
        {
            "id": "taxhub-local-broker-ytd",
            "name": "Tax Hub Local Broker YTD MCP (Built-in Starter)",
            "category": "brokerage_ytd",
            "privacy_tier": "local_only",
            "marketplace_id": None,
            "transport": "stdio",
            "description": (
                "Built-in local Python stdio MCP server reading Robinhood / broker CSVs "
                "on disk (or --demo synthetic mode) to compute YTD realized ST/LT P&L, dividends, "
                "and interest without leaving your machine."
            ),
            "tax_use_cases": [
                "Mid-year realized ST/LT gain & loss YTD snapshots",
                "Dividend & interest income aggregation",
                "Read-only local Robinhood / exchange CSV inspection",
            ],
            "standard_tools_supported": ["fetch_ytd_pnl", "fetch_dividends_interest", "fetch_statements"],
            "default_config": {
                "id": "local-broker-ytd",
                "name": "Local Broker YTD (Starter)",
                "transport": "stdio",
                "command": py_exe,
                "args": starter_args,
                "env_keys": [],
                "source_label": "Local Broker MCP",
                "country_code": "US",
                "catalog_id": "taxhub-local-broker-ytd",
                "read_only": True,
                "notes": starter_notes,
            },
        },
        {
            "id": "local-robinhood-bridge",
            "name": "Local Brokerage / Robinhood Bridge (Loopback HTTP)",
            "category": "brokerage_ytd",
            "privacy_tier": "local_only",
            "marketplace_id": None,
            "transport": "http",
            "description": (
                "Connect to a user-run loopback HTTP MCP bridge (e.g. a local read-only Robinhood "
                "or brokerage script) exposing fetch_ytd_pnl and fetch_dividends_interest on 127.0.0.1."
            ),
            "tax_use_cases": [
                "Live mid-year realized & unrealized P&L check-ins",
                "Quarterly estimated tax target tracking",
            ],
            "standard_tools_supported": ["fetch_ytd_pnl", "fetch_dividends_interest", "fetch_statements"],
            "default_config": {
                "id": "local-robinhood-bridge",
                "name": "Local Brokerage Bridge",
                "transport": "http",
                "url": "http://127.0.0.1:8765/mcp",
                "allow_remote": False,
                "remote_consent_accepted": False,
                "env_keys": ["AUTH_TOKEN"],
                "source_label": "Robinhood MCP",
                "country_code": "US",
                "catalog_id": "local-robinhood-bridge",
                "read_only": True,
                "notes": "Requires your local bridge process listening on http://127.0.0.1:8765/mcp.",
            },
        },
        {
            "id": "local-filesystem",
            "name": "Local Filesystem MCP (Official Stdio)",
            "category": "documents_storage",
            "privacy_tier": "local_only",
            "marketplace_id": None,
            "transport": "stdio",
            "description": (
                "Official @modelcontextprotocol/server-filesystem server scoped read-only to "
                "a local folder of downloaded tax PDFs, monthly statements, or receipts."
            ),
            "tax_use_cases": [
                "Browse monthly brokerage PDFs and paystub folders",
                "Verify document completeness across tax years",
            ],
            "standard_tools_supported": [],
            "default_config": {
                "id": "local-tax-folder",
                "name": "Local Tax Docs Folder",
                "transport": "stdio",
                "command": "npx",
                "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
                "env_keys": [],
                "source_label": "Local Filesystem",
                "country_code": "US",
                "catalog_id": "local-filesystem",
                "read_only": True,
                "notes": "Set the last argument to your local statements directory path.",
            },
        },
        {
            "id": "local-sqlite",
            "name": "Local SQLite MCP",
            "category": "accounting_spreadsheets",
            "privacy_tier": "local_only",
            "marketplace_id": None,
            "transport": "stdio",
            "description": (
                "Query local personal accounting or expense SQLite ledgers (via uvx mcp-server-sqlite)."
            ),
            "tax_use_cases": [
                "Inspect personal bookkeeping ledgers locally",
                "Reconcile rental income and deductible expenses",
            ],
            "standard_tools_supported": [],
            "default_config": {
                "id": "local-sqlite-ledger",
                "name": "Local SQLite Ledger",
                "transport": "stdio",
                "command": "uvx",
                "args": ["mcp-server-sqlite", "--db-path", "ledger.db"],
                "env_keys": [],
                "source_label": "SQLite Ledger",
                "country_code": "US",
                "catalog_id": "local-sqlite",
                "read_only": True,
                "notes": "Requires uv/uvx installed locally.",
            },
        },
        {
            "id": "marketplace-gdrive",
            "name": "Google Drive",
            "category": "documents_storage",
            "privacy_tier": "cloud_opt_in",
            "marketplace_id": "antigravity-plugins-official/plugin/gdrive",
            "transport": "stdio",
            "description": "Search, inspect, and download archived W-2s, 1099s, Form 16s, and monthly statements stored in Google Drive.",
            "tax_use_cases": [
                "Locate missing prior-year returns & IRS transcripts",
                "Fetch monthly brokerage PDFs saved to Drive",
            ],
            "standard_tools_supported": [],
            "default_config": {
                "id": "google-drive-mcp",
                "name": "Google Drive MCP",
                "transport": "stdio",
                "command": "npx",
                "args": ["-y", "@modelcontextprotocol/server-gdrive"],
                "env_keys": ["GDRIVE_CREDENTIALS_PATH"],
                "source_label": "Google Drive",
                "country_code": "US",
                "catalog_id": "marketplace-gdrive",
                "read_only": True,
                "notes": "Also available natively in the Agent Marketplace as antigravity-plugins-official/plugin/gdrive.",
            },
        },
        {
            "id": "marketplace-gmail",
            "name": "Gmail",
            "category": "documents_storage",
            "privacy_tier": "cloud_opt_in",
            "marketplace_id": "antigravity-plugins-official/plugin/gmail",
            "transport": "http",
            "description": "Search emailed 1099 tax-form notices, municipal property tax bills, HOA invoices, and 501(c)(3) donation receipts.",
            "tax_use_cases": [
                "Check which issuers sent tax statements",
                "Find deductible charity receipts & rental bills",
            ],
            "standard_tools_supported": [],
            "default_config": {
                "id": "gmail-mcp",
                "name": "Gmail MCP",
                "transport": "http",
                "url": "http://127.0.0.1:8771/mcp",
                "env_keys": ["AUTH_TOKEN"],
                "source_label": "Gmail",
                "country_code": "US",
                "catalog_id": "marketplace-gmail",
                "read_only": True,
                "notes": "Official plugin: antigravity-plugins-official/plugin/gmail.",
            },
        },
        {
            "id": "marketplace-gsheets",
            "name": "Google Sheets",
            "category": "accounting_spreadsheets",
            "privacy_tier": "cloud_opt_in",
            "marketplace_id": "antigravity-plugins-official/plugin/gsheets",
            "transport": "http",
            "description": "Read rental property expense spreadsheets, quarterly advance-tax trackers, and custom YTD P&L workbooks.",
            "tax_use_cases": [
                "Import Schedule E rental expenses tracked in Sheets",
                "Track estimated tax payments across quarters",
            ],
            "standard_tools_supported": ["fetch_ytd_pnl"],
            "default_config": {
                "id": "google-sheets-mcp",
                "name": "Google Sheets MCP",
                "transport": "http",
                "url": "http://127.0.0.1:8772/mcp",
                "env_keys": ["AUTH_TOKEN"],
                "source_label": "Google Sheets",
                "country_code": "US",
                "catalog_id": "marketplace-gsheets",
                "read_only": True,
                "notes": "Official plugin: antigravity-plugins-official/plugin/gsheets.",
            },
        },
        {
            "id": "marketplace-zohobooks",
            "name": "Zoho Books",
            "category": "accounting_spreadsheets",
            "privacy_tier": "cloud_opt_in",
            "marketplace_id": "antigravity-plugins-partners/plugin/zohobooks-antigravity",
            "transport": "http",
            "description": "Access invoicing, bills, banking, and tax ledgers in Zoho Books (popular for US Schedule C and India GST / ITR).",
            "tax_use_cases": [
                "India & US small-business profit and loss reconciliation",
                "TDS & quarterly Advance Tax cashflow tracking",
            ],
            "standard_tools_supported": ["fetch_ytd_pnl"],
            "default_config": {
                "id": "zoho-books-mcp",
                "name": "Zoho Books MCP",
                "transport": "http",
                "url": "http://127.0.0.1:8773/mcp",
                "env_keys": ["ZOHO_OAUTH_TOKEN"],
                "source_label": "Zoho Books",
                "country_code": "IN",
                "catalog_id": "marketplace-zohobooks",
                "read_only": True,
                "notes": "Partner plugin: antigravity-plugins-partners/plugin/zohobooks-antigravity.",
            },
        },
        {
            "id": "marketplace-stripe",
            "name": "Stripe",
            "category": "accounting_spreadsheets",
            "privacy_tier": "cloud_opt_in",
            "marketplace_id": "antigravity-plugins-partners/plugin/stripe",
            "transport": "http",
            "description": "Read gross customer payments, refunds, and payouts via Stripe MCP to reconcile 1099-K & self-employment revenue.",
            "tax_use_cases": [
                "Reconcile Form 1099-K gross revenue & fees",
                "Track YTD freelance / SaaS income for quarterly estimates",
            ],
            "standard_tools_supported": ["fetch_ytd_pnl"],
            "default_config": {
                "id": "stripe-mcp",
                "name": "Stripe MCP",
                "transport": "http",
                "url": "https://mcp.stripe.com",
                "allow_remote": True,
                "remote_consent_accepted": False,
                "env_keys": ["STRIPE_SECRET_KEY", "AUTH_TOKEN"],
                "source_label": "Stripe",
                "country_code": "US",
                "catalog_id": "marketplace-stripe",
                "read_only": True,
                "notes": "Partner plugin: antigravity-plugins-partners/plugin/stripe. Remote HTTPS requires explicit opt-in consent.",
            },
        },
        {
            "id": "marketplace-dropbox",
            "name": "Dropbox",
            "category": "documents_storage",
            "privacy_tier": "cloud_opt_in",
            "marketplace_id": "antigravity-plugins-partners/plugin/dropbox",
            "transport": "http",
            "description": "Search and retrieve scanned tax receipts, closing disclosures, and prior-year returns archived in Dropbox.",
            "tax_use_cases": [
                "Pull scanned PDF receipts for Schedule E properties",
                "Collect prior-year tax archives",
            ],
            "standard_tools_supported": [],
            "default_config": {
                "id": "dropbox-mcp",
                "name": "Dropbox MCP",
                "transport": "http",
                "url": "http://127.0.0.1:8774/mcp",
                "env_keys": ["DROPBOX_TOKEN"],
                "source_label": "Dropbox",
                "country_code": "US",
                "catalog_id": "marketplace-dropbox",
                "read_only": True,
                "notes": "Partner plugin: antigravity-plugins-partners/plugin/dropbox.",
            },
        },
        {
            "id": "marketplace-notion",
            "name": "Notion",
            "category": "documents_storage",
            "privacy_tier": "cloud_opt_in",
            "marketplace_id": "antigravity-plugins-partners/plugin/notion",
            "transport": "http",
            "description": "Read tax prep checklists, rental improvement logs, and itemized donation notes tracked in Notion.",
            "tax_use_cases": [
                "Sync annual charitable & property improvement logs",
                "Collect CPA preparation notes",
            ],
            "standard_tools_supported": [],
            "default_config": {
                "id": "notion-mcp",
                "name": "Notion MCP",
                "transport": "http",
                "url": "https://mcp.notion.com/mcp",
                "allow_remote": True,
                "remote_consent_accepted": False,
                "env_keys": ["NOTION_TOKEN", "AUTH_TOKEN"],
                "source_label": "Notion",
                "country_code": "US",
                "catalog_id": "marketplace-notion",
                "read_only": True,
                "notes": "Partner plugin: antigravity-plugins-partners/plugin/notion. Remote HTTPS requires explicit opt-in consent.",
            },
        },
    ]
