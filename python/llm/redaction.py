"""Deterministic pre-send PII redaction for opt-in cloud LLM requests.

Scrubs SSNs, IRS IP PINs, labeled bank routing/account numbers, and optional
user-defined phrases before text leaves the machine, while leaving dollar
figures, box numbers, dates, and tax form labels intact.
"""
from __future__ import annotations

import re

SSN_DASHED_RE = re.compile(r"\b(?!000|666|9\d{2})\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")
SSN_LABELED_RE = re.compile(
    r"((?:social\s+security\s*(?:no|num|number|#)?|ssn|tin)\s*[:#]?\s*)(\d{9})\b",
    re.I,
)
IP_PIN_RE = re.compile(
    r"((?:ip\s*pin|identity\s+protection\s+pin)\s*[:#]?\s*)(\d{6})\b",
    re.I,
)
ROUTING_RE = re.compile(
    r"((?:routing|aba|rtn)\s*(?:no|num|number|#)?\s*[:#]?\s*)(\d{9})\b",
    re.I,
)
ACCOUNT_RE = re.compile(
    r"((?:bank\s+|checking\s+|savings\s+|direct\s+deposit\s+)?account\s*(?:no|num|number|#)\s*[:#]?\s*)(\d{6,17})\b",
    re.I,
)


def redact_text(text: str, custom_terms: list[str] | None = None) -> tuple[str, int]:
    """Return (redacted_text, replacement_count). Pure deterministic code."""
    if not text:
        return text, 0

    count = 0

    def _sub(pattern: re.Pattern, repl, value: str) -> str:
        nonlocal count
        updated, n = pattern.subn(repl, value)
        count += n
        return updated

    out = _sub(SSN_DASHED_RE, "[REDACTED_SSN]", text)
    out = _sub(SSN_LABELED_RE, r"\1[REDACTED_SSN]", out)
    out = _sub(IP_PIN_RE, r"\1[REDACTED_IP_PIN]", out)
    out = _sub(ROUTING_RE, r"\1[REDACTED_ROUTING]", out)
    out = _sub(ACCOUNT_RE, r"\1[REDACTED_ACCOUNT]", out)

    for raw_term in custom_terms or []:
        term = (raw_term or "").strip()
        if len(term) < 2:
            continue
        pattern = re.compile(re.escape(term), re.I)
        out = _sub(pattern, "[REDACTED]", out)

    return out, count
