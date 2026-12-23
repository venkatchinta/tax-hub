#!/usr/bin/env python3
"""Starter read-only local stdio MCP server CLI wrapper for Tax Document Hub.

Usage:
  python scripts/mcp_broker_template.py --demo
  python scripts/mcp_broker_template.py --csv-dir C:/path/to/local/broker-csvs
  python scripts/mcp_broker_template.py --csv-file C:/path/to/robinhood.csv
"""
from __future__ import annotations

import sys
from pathlib import Path

PYTHON_DIR = Path(__file__).resolve().parent.parent / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from mcp_hub.broker_stdio import run_stdio_server  # noqa: E402


if __name__ == "__main__":
    run_stdio_server()
