"""Deterministic post-extraction checks. No LLM involvement — tax math stays predictable."""
from __future__ import annotations

import re
from datetime import date

EIN_RE = re.compile(r"^\d{2}-?\d{7}$")
YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")
YOY_DELTA_THRESHOLD = 0.40  # flag a >40% swing against the prior year

# Fields that legitimately hold negative values (losses or pass-through results).
SIGNED_K1_FIELDS = {
    "ordinary_business_income",
    "rental_real_estate_income",
    "self_employment_earnings_box14",
    "qbi_income_box20_z",
    "beginning_capital_account",
    "ending_capital_account",
}

US_FINAL_ASSEMBLY_VIN_PREFIXES = {"1", "4", "5"}


def validate(doc_type: str, fields: dict, tax_year: int, prior_fields: dict | None = None) -> list[str]:
    """Return human-readable warnings. Never raises, never blocks ingestion."""
    warnings: list[str] = []
    warnings += _check_year(fields, tax_year)
    warnings += _check_amounts(doc_type, fields)
    warnings += _check_ein(fields)
    warnings += _check_doc_specific(doc_type, fields, tax_year)
    if prior_fields:
        warnings += _check_yoy(fields, prior_fields)
    return warnings


def _check_year(fields: dict, tax_year: int) -> list[str]:
    found = fields.get("tax_year")
    if found and not isinstance(found, bool) and int(found) != tax_year:
        return [f"Document says tax year {found}, but it was filed under {tax_year}."]
    return []


def _check_amounts(doc_type: str, fields: dict) -> list[str]:
    warnings = []
    for key, value in fields.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or key in {"tax_year", "vehicle_year"}:
            continue
        allow_negative = "loss" in key or "adjustment" in key or (doc_type == "K-1" and key in SIGNED_K1_FIELDS)
        if value < 0 and not allow_negative:
            warnings.append(f"{key} is negative ({value}). Confirm this is correct.")
        if abs(value) > 100_000_000:
            warnings.append(f"{key} is implausibly large ({value}). Likely a misread.")
    return warnings


def _check_ein(fields: dict) -> list[str]:
    warnings: list[str] = []
    for key in ("employer_ein", "entity_ein", "organization_ein"):
        value = fields.get(key)
        if value and not EIN_RE.match(str(value).strip()):
            warnings.append(f"{key} '{value}' is not in EIN format (12-3456789).")
    return warnings


def _extract_year(raw: str | None) -> int | None:
    if not raw:
        return None
    match = YEAR_RE.search(str(raw))
    return int(match.group(0)) if match else None


def _check_doc_specific(doc_type: str, f: dict, tax_year: int) -> list[str]:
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
        deferral_401k = (f.get("box12_d_401k") or 0) + (f.get("box12_aa_roth_401k") or 0)
        if deferral_401k > 34_750:
            warnings.append(
                f"Combined Box 12 D/AA 401(k) deferrals ({deferral_401k:,.2f}) exceed annual limits. Verify."
            )
        box12_w = f.get("box12_w_employer_hsa")
        if box12_w and box12_w > 10_300:
            warnings.append(f"Box 12 Code W HSA contributions ({box12_w:,.2f}) exceed typical annual limits. Verify.")

    if doc_type == "1099-DIV":
        total, qualified = f.get("total_ordinary_dividends_box1a"), f.get("qualified_dividends_box1b")
        if total is not None and qualified is not None and qualified > total:
            warnings.append("Qualified dividends (1b) exceed total ordinary dividends (1a).")

    if doc_type in {"1099-B", "1099-DA"}:
        for term in ("short_term", "long_term"):
            proceeds = f.get(f"{term}_proceeds")
            basis = f.get(f"{term}_cost_basis")
            if proceeds is not None and basis is not None and basis > proceeds * 10 and proceeds > 0:
                warnings.append(f"{term} cost basis is far above proceeds. Verify the figures.")
        if doc_type == "1099-DA" and f.get("basis_reported_to_irs") is False:
            warnings.append(
                "1099-DA cost basis was not reported to the IRS — reconcile basis against your crypto ledger."
            )

    if doc_type == "1099-R":
        gross, taxable = f.get("gross_distribution_box1"), f.get("taxable_amount_box2a")
        if gross is not None and taxable is not None and taxable > gross:
            warnings.append("Taxable amount (Box 2a) exceeds gross distribution (Box 1). Verify.")
        raw_codes = str(f.get("distribution_codes_box7") or "").upper()
        codes = {tok for tok in re.split(r"[^A-Z0-9]+", raw_codes) if tok}
        if "P" in codes:
            warnings.append(
                "Box 7 includes code P (excess contribution taxable in a prior year) — "
                "verify whether a prior-year Form 1040-X amendment is required."
            )
        if codes & {"1", "J"}:
            warnings.append(
                "Box 7 includes an early-distribution code (1 or J) — "
                "verify whether Form 5329 or an early-distribution exception applies."
            )

    if doc_type == "1098":
        interest, principal = f.get("mortgage_interest_box1"), f.get("outstanding_principal_box2")
        if interest and principal and interest > principal * 0.15:
            warnings.append("Mortgage interest is over 15% of outstanding principal. Verify Box 1.")

    if doc_type == "5498-SA":
        total = f.get("total_contributions_box3")
        if total and total > 10_300:
            warnings.append(f"HSA contributions of {total} exceed typical annual limits. Verify.")

    if doc_type == "K-1":
        pct = f.get("ownership_percentage")
        if pct is not None and (pct <= 0 or pct > 100):
            warnings.append(f"Ownership percentage ({pct}%) must be between 0% and 100%. Verify.")

    if doc_type == "charitable_receipt":
        if f.get("tax_deductible") is False:
            warnings.append(
                "Marked as not tax-deductible — exclude from Schedule A charitable deductions."
            )
        donated_year = _extract_year(f.get("donation_date"))
        if donated_year and donated_year != tax_year:
            warnings.append(
                f"Donation date is in {donated_year}, not {tax_year} — cash-basis deductions apply in the year paid."
            )

    if doc_type == "vehicle_purchase":
        price, sales_tax = f.get("sale_price"), f.get("sales_tax_paid")
        if price and sales_tax and price > 0 and sales_tax > price * 0.15:
            warnings.append("Vehicle sales tax exceeds 15% of sale price. Verify both figures.")
        vin = (f.get("vin") or "").strip().upper()
        if vin:
            if len(vin) != 17:
                warnings.append(f"VIN '{vin}' is {len(vin)} characters (expected 17). Verify.")
            elif vin[0] not in US_FINAL_ASSEMBLY_VIN_PREFIXES:
                warnings.append(
                    f"VIN begins with '{vin[0]}' (non-U.S. final assembly) — confirm eligibility if claiming U.S.-assembled vehicle deductions."
                )

    return warnings


def _check_yoy(fields: dict, prior: dict) -> list[str]:
    warnings = []
    for key, value in fields.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or key in {"tax_year", "vehicle_year"}:
            continue
        prior_value = prior.get(key)
        if isinstance(prior_value, bool) or not isinstance(prior_value, (int, float)) or prior_value == 0:
            continue
        delta = abs(value - prior_value) / abs(prior_value)
        if delta > YOY_DELTA_THRESHOLD:
            direction = "up" if value > prior_value else "down"
            warnings.append(
                f"{key} is {direction} {delta:.0%} from last year ({prior_value} to {value})."
            )
    return warnings


PRIOR_YEARS_WINDOW = 7


def current_tax_year_default() -> int:
    """Most people file for the prior calendar year."""
    return date.today().year - 1


def selectable_tax_years(
    configured_years: list[int] | None = None,
    today: date | None = None,
    lookback_years: int = PRIOR_YEARS_WINDOW,
) -> list[int]:
    """Return current calendar year plus the last `lookback_years` years (descending),
    merged with any older configured years already stored in the database.
    """
    current = (today or date.today()).year
    window = set(range(current, current - lookback_years - 1, -1))
    if configured_years:
        window.update(int(y) for y in configured_years)
    return sorted(window, reverse=True)
