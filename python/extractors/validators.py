"""Deterministic post-extraction checks. No LLM involvement — tax math stays predictable."""
from __future__ import annotations

import re
from datetime import date

EIN_RE = re.compile(r"^\d{2}-?\d{7}$")
YOY_DELTA_THRESHOLD = 0.40  # flag a >40% swing against the prior year


def validate(doc_type: str, fields: dict, tax_year: int, prior_fields: dict | None = None) -> list[str]:
    """Return human-readable warnings. Never raises, never blocks ingestion."""
    warnings: list[str] = []
    warnings += _check_year(fields, tax_year)
    warnings += _check_amounts(fields)
    warnings += _check_ein(fields)
    warnings += _check_doc_specific(doc_type, fields)
    if prior_fields:
        warnings += _check_yoy(fields, prior_fields)
    return warnings


def _check_year(fields: dict, tax_year: int) -> list[str]:
    found = fields.get("tax_year")
    if found and int(found) != tax_year:
        return [f"Document says tax year {found}, but it was filed under {tax_year}."]
    return []


def _check_amounts(fields: dict) -> list[str]:
    warnings = []
    for key, value in fields.items():
        if not isinstance(value, (int, float)) or key == "tax_year":
            continue
        if value < 0 and "loss" not in key and "adjustment" not in key:
            warnings.append(f"{key} is negative ({value}). Confirm this is correct.")
        if abs(value) > 100_000_000:
            warnings.append(f"{key} is implausibly large ({value}). Likely a misread.")
    return warnings


def _check_ein(fields: dict) -> list[str]:
    for key in ("employer_ein", "entity_ein"):
        value = fields.get(key)
        if value and not EIN_RE.match(str(value).strip()):
            return [f"{key} '{value}' is not in EIN format (12-3456789)."]
    return []


def _check_doc_specific(doc_type: str, f: dict) -> list[str]:
    warnings: list[str] = []

    if doc_type == "W-2":
        w1, w3 = f.get("wages_box1"), f.get("social_security_wages_box3")
        if w1 and w3 and abs(w1 - w3) / max(w1, w3) > 0.5:
            warnings.append("Box 1 and Box 3 wages differ by more than 50%. Verify both.")
        ss_wages, ss_tax = f.get("social_security_wages_box3"), f.get("social_security_tax_box4")
        if ss_wages and ss_tax:
            expected = round(ss_wages * 0.062, 2)
            if abs(ss_tax - expected) > max(5.0, expected * 0.05):
                warnings.append(
                    f"Box 4 Social Security tax ({ss_tax}) is not ~6.2% of Box 3 ({expected} expected)."
                )

    if doc_type == "1099-DIV":
        total, qualified = f.get("total_ordinary_dividends_box1a"), f.get("qualified_dividends_box1b")
        if total is not None and qualified is not None and qualified > total:
            warnings.append("Qualified dividends (1b) exceed total ordinary dividends (1a).")

    if doc_type == "1099-B":
        for term in ("short_term", "long_term"):
            proceeds = f.get(f"{term}_proceeds")
            basis = f.get(f"{term}_cost_basis")
            if proceeds is not None and basis is not None and basis > proceeds * 10 and proceeds > 0:
                warnings.append(f"{term} cost basis is far above proceeds. Verify the figures.")

    if doc_type == "1098":
        interest, principal = f.get("mortgage_interest_box1"), f.get("outstanding_principal_box2")
        if interest and principal and interest > principal * 0.15:
            warnings.append("Mortgage interest is over 15% of outstanding principal. Verify Box 1.")

    if doc_type == "5498-SA":
        total = f.get("total_contributions_box3")
        if total and total > 10_300:
            warnings.append(f"HSA contributions of {total} exceed typical annual limits. Verify.")

    return warnings


def _check_yoy(fields: dict, prior: dict) -> list[str]:
    warnings = []
    for key, value in fields.items():
        if not isinstance(value, (int, float)) or key == "tax_year":
            continue
        prior_value = prior.get(key)
        if not isinstance(prior_value, (int, float)) or prior_value == 0:
            continue
        delta = abs(value - prior_value) / abs(prior_value)
        if delta > YOY_DELTA_THRESHOLD:
            direction = "up" if value > prior_value else "down"
            warnings.append(
                f"{key} is {direction} {delta:.0%} from last year ({prior_value} to {value})."
            )
    return warnings


def current_tax_year_default() -> int:
    """Most people file for the prior calendar year."""
    return date.today().year - 1
