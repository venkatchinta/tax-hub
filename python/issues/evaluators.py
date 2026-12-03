"""Evaluators.

Each evaluator inspects one year and yields Finding objects. They are pure
functions of the database plus the prior-year snapshot — no model, no network,
no writes — which keeps every finding reproducible and explainable.

Severity means:
    blocker  — filing on this would likely be wrong
    warning  — probably fine, but worth a look
    info     — context, no action implied
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field

from issues import snapshot as snap
from models import schedule_e

# Relative change that counts as worth mentioning.
YOY_THRESHOLD = 0.30
YOY_ABSOLUTE_FLOOR = 500.0   # ignore big percentage swings on trivial amounts

# IRS annual statutory thresholds (keyed by tax year, falling back to nearest year).
SS_WAGE_BASE = {
    2023: 160_200.0,
    2024: 168_600.0,
    2025: 176_100.0,
    2026: 184_500.0,
}

# (self-only limit, family limit); catch-up is +$1,000 per age-55+ spouse.
HSA_LIMITS = {
    2023: (3_850.0, 7_750.0),
    2024: (4_150.0, 8_300.0),
    2025: (4_300.0, 8_550.0),
    2026: (4_400.0, 8_750.0),
}

# Form 8959 (Additional Medicare Tax 0.9%) and Form 8960 (NIIT 3.8%) statutory thresholds.
MEDICARE_NIIT_THRESHOLDS = {
    "married_filing_jointly": 250_000.0,
    "qualifying_surviving_spouse": 250_000.0,
    "married_filing_separately": 125_000.0,
    "single": 200_000.0,
    "head_of_household": 200_000.0,
}

REGISTRY: list = []


@dataclass
class Finding:
    code: str
    severity: str
    category: str
    title: str
    detail: str = ""
    suggested_action: str = ""
    entity_type: str | None = None
    entity_id: int | None = None
    key: str = ""          # distinguishes findings from the same evaluator

    def fingerprint(self) -> str:
        return f"{self.code}:{self.key or f'{self.entity_type}:{self.entity_id}'}"


@dataclass
class Context:
    conn: sqlite3.Connection
    tax_year: int
    prior: dict | None = None
    current: dict = field(default_factory=dict)


def evaluator(func):
    REGISTRY.append(func)
    return func


def _money(value: float) -> str:
    return f"${value:,.2f}"


def _pct(current: float, prior: float) -> float:
    return (current - prior) / abs(prior) if prior else 0.0


def _num(fields: dict, key: str) -> float:
    val = fields.get(key)
    return float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else 0.0


def _nearest_year_value(table: dict[int, object], tax_year: int):
    if tax_year in table:
        return table[tax_year]
    years = sorted(table)
    return table[years[0]] if tax_year < years[0] else table[years[-1]]


def _load_profile(conn: sqlite3.Connection, tax_year: int) -> dict:
    row = conn.execute(
        "SELECT profile_json FROM tax_years WHERE year = ?", (tax_year,)
    ).fetchone()
    if not row:
        return {}
    try:
        return json.loads(row["profile_json"])
    except (TypeError, ValueError):
        return {}


def _verified_docs(
    conn: sqlite3.Connection,
    tax_year: int,
    doc_types: tuple[str, ...] | None = None,
) -> list[dict]:
    sql = (
        "SELECT id, doc_type, source, original_filename, extracted_json "
        "FROM documents WHERE tax_year = ? AND status = 'verified'"
    )
    params: list = [tax_year]
    if doc_types:
        marks = ",".join("?" for _ in doc_types)
        sql += f" AND doc_type IN ({marks})"
        params.extend(doc_types)
    sql += " ORDER BY id"

    docs: list[dict] = []
    for row in conn.execute(sql, params):
        try:
            fields = json.loads(row["extracted_json"] or "{}")
        except (TypeError, ValueError):
            fields = {}
        docs.append({
            "id": row["id"],
            "doc_type": row["doc_type"],
            "source": row["source"],
            "original_filename": row["original_filename"],
            "fields": fields if isinstance(fields, dict) else {},
        })
    return docs


def _extract_year(raw: object) -> int | None:
    """Parse a 4-digit calendar year from ISO or US date strings (e.g. 2026-01-15, 01/15/2026)."""
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    m = re.match(r"^(\d{4})[-/]\d{1,2}[-/]\d{1,2}", text)
    if m:
        return int(m.group(1))
    m = re.match(r"^\d{1,2}[-/]\d{1,2}[-/](\d{4})$", text)
    if m:
        return int(m.group(1))
    return None


def _box7_codes(raw: object) -> set[str]:
    """Normalize Form 1099-R Box 7 distribution code strings like 'P', 'P8', '1B', 'P, 8'."""
    if not raw or not isinstance(raw, str):
        return set()
    codes: set[str] = set()
    for token in re.split(r"[\s,;/]+", raw.strip().upper()):
        if not token:
            continue
        if len(token) <= 2 and token.isalnum():
            codes.update(token)
        else:
            codes.add(token)
    return codes


# =======================================================================
# Missing documents
# =======================================================================

@evaluator
def missing_expected_documents(ctx: Context):
    """The profile said to expect it and it never arrived."""
    rows = ctx.conn.execute(
        "SELECT id, label, doc_type, category, expected_source, status "
        "FROM checklist_items WHERE tax_year = ? AND status = 'expected'",
        (ctx.tax_year,),
    ).fetchall()

    for row in rows:
        yield Finding(
            code="missing_document",
            severity="blocker",
            category="documents",
            title=f"{row['label']} has not been added",
            detail=(
                f"Your profile expects a {row['doc_type']}"
                + (f" from {row['expected_source']}" if row["expected_source"] else "")
                + ", but nothing has been filed against it."
            ),
            suggested_action=(
                "Add the document, or edit your profile if you no longer expect it."
            ),
            entity_type="checklist_item",
            entity_id=row["id"],
            key=f"checklist:{row['id']}",
        )


@evaluator
def received_but_unverified(ctx: Context):
    """Extracted but never confirmed. The figures do not count yet."""
    rows = ctx.conn.execute(
        "SELECT id, doc_type, source, original_filename FROM documents "
        "WHERE tax_year = ? AND status IN ('extracted', 'error')",
        (ctx.tax_year,),
    ).fetchall()

    for row in rows:
        yield Finding(
            code="unverified_document",
            severity="blocker",
            category="documents",
            title=f"{row['doc_type'] or 'A document'} is waiting for your review",
            detail=(
                f"{row['original_filename']} was read but you have not confirmed the figures. "
                "Nothing counts toward your return until you do."
            ),
            suggested_action="Open the document and confirm or correct each field.",
            entity_type="document",
            entity_id=row["id"],
            key=f"document:{row['id']}",
        )


@evaluator
def document_present_last_year_absent_now(ctx: Context):
    """You had one last year and nothing this year — often a forgotten account."""
    if not ctx.prior:
        return

    current_types = {
        (d["doc_type"], (d.get("source") or "").lower())
        for d in ctx.current.get("documents", [])
    }
    current_bare = {t for t, _ in current_types}

    checklist_types = {
        item["doc_type"] for item in ctx.current.get("checklist", [])
    }

    for prior_doc in ctx.prior.get("documents", []):
        doc_type = prior_doc["doc_type"]
        source = (prior_doc.get("source") or "").lower()
        if (doc_type, source) in current_types or doc_type in current_bare:
            continue
        if doc_type in checklist_types:
            continue  # already covered by the missing-document check

        yield Finding(
            code="missing_vs_prior_year",
            severity="warning",
            category="documents",
            title=f"You filed a {doc_type} last year but not this year",
            detail=(
                f"Last year's return included a {doc_type}"
                + (f" from {prior_doc['source']}" if prior_doc.get("source") else "")
                + ". Nothing similar has been added for this year."
            ),
            suggested_action=(
                "Add it if the account is still open, or ignore this if you closed it."
            ),
            key=f"prior_doc:{doc_type}:{source}",
        )


# =======================================================================
# Year-over-year deltas
# =======================================================================

@evaluator
def year_over_year_field_deltas(ctx: Context):
    """A figure moved sharply against last year. Usually real, sometimes a misread."""
    if not ctx.prior:
        return

    for doc in ctx.current.get("documents", []):
        prior_doc = snap.find_document(ctx.prior, doc["doc_type"], doc.get("source"))
        if not prior_doc:
            continue

        for field_name, value in doc["fields"].items():
            prior_value = prior_doc["fields"].get(field_name)
            if not isinstance(prior_value, (int, float)) or prior_value == 0:
                continue
            if abs(value) < YOY_ABSOLUTE_FLOOR and abs(prior_value) < YOY_ABSOLUTE_FLOOR:
                continue

            change = _pct(value, prior_value)
            if abs(change) < YOY_THRESHOLD:
                continue

            direction = "up" if change > 0 else "down"
            label = field_name.replace("_box", " (box ").replace("_", " ")
            if "(box" in label:
                label += ")"

            yield Finding(
                code="yoy_delta",
                severity="warning",
                category="consistency",
                title=(
                    f"{doc['doc_type']} {label} is {direction} {abs(change):.0%} "
                    "from last year"
                ),
                detail=(
                    f"{_money(prior_value)} last year, {_money(value)} this year"
                    + (f", on the {doc['doc_type']} from {doc['source']}" if doc.get("source") else "")
                    + "."
                ),
                suggested_action=(
                    "Check the figure against the source document. A large swing is often "
                    "real, but it is also what a misread digit looks like."
                ),
                entity_type="document",
                entity_id=doc["id"],
                key=f"yoy:{doc['doc_type']}:{doc.get('source')}:{field_name}",
            )


@evaluator
def rental_total_swing(ctx: Context):
    if not ctx.prior:
        return

    prior_props = ctx.prior.get("rental", {}).get("properties", {})
    for label, current in ctx.current.get("rental", {}).get("properties", {}).items():
        prior = prior_props.get(label)
        if not prior:
            continue
        prior_total = prior.get("total_deductible", 0.0)
        current_total = current.get("total_deductible", 0.0)
        if prior_total < YOY_ABSOLUTE_FLOOR:
            continue

        change = _pct(current_total, prior_total)
        if abs(change) < YOY_THRESHOLD:
            continue

        yield Finding(
            code="rental_yoy_swing",
            severity="warning",
            category="rental",
            title=(
                f"{label} expenses are {'up' if change > 0 else 'down'} "
                f"{abs(change):.0%} from last year"
            ),
            detail=(
                f"{_money(prior_total)} last year, {_money(current_total)} this year. "
                "A drop often means a bank export was never imported."
            ),
            suggested_action="Confirm every card and bank statement for the year is in.",
            key=f"rental_swing:{label}",
        )


# =======================================================================
# Cross-document consistency
# =======================================================================

@evaluator
def duplicate_documents(ctx: Context):
    """Two verified documents of the same type from the same issuer."""
    rows = ctx.conn.execute(
        "SELECT doc_type, source, COUNT(*) n, GROUP_CONCAT(id) ids FROM documents "
        "WHERE tax_year = ? AND status = 'verified' AND source IS NOT NULL "
        "GROUP BY doc_type, LOWER(source) HAVING n > 1",
        (ctx.tax_year,),
    ).fetchall()

    for row in rows:
        yield Finding(
            code="duplicate_document",
            severity="warning",
            category="consistency",
            title=f"{row['n']} {row['doc_type']} forms from {row['source']}",
            detail=(
                "Two documents of the same type from the same issuer usually means one is a "
                "corrected version or a duplicate copy. Filing both would double-count."
            ),
            suggested_action="Keep the correct one and remove the other.",
            key=f"dupe:{row['doc_type']}:{(row['source'] or '').lower()}",
        )


@evaluator
def hsa_contributions_over_limit(ctx: Context):
    """Combined 5498-SA and W-2 Box 12 Code W check against annual IRS HSA limits."""
    profile = _load_profile(ctx.conn, ctx.tax_year)
    filing_status = profile.get("filing_status") or "married_filing_jointly"
    self_only, family = _nearest_year_value(HSA_LIMITS, ctx.tax_year)
    # Allow age-55+ catch-up headroom (+$1,000 single; +$2,000 if both spouses 55+).
    if filing_status == "single":
        max_limit = self_only + 1_000.0
        plan_label = "self-only"
    else:
        max_limit = family + 2_000.0
        plan_label = "family"

    docs_5498 = _verified_docs(ctx.conn, ctx.tax_year, ("5498-SA",))
    docs_w2 = _verified_docs(ctx.conn, ctx.tax_year, ("W-2",))

    total_5498 = round(sum(_num(d["fields"], "total_contributions_box3") for d in docs_5498), 2)
    total_w2_code_w = round(sum(_num(d["fields"], "box12_w_employer_hsa") for d in docs_w2), 2)

    # 5498-SA Box 3 already includes employer + payroll Box 12 Code W, so do not double-add.
    effective_total = max(total_5498, total_w2_code_w)
    anchor = (docs_5498[0] if total_5498 >= total_w2_code_w and docs_5498 else (docs_w2[0] if docs_w2 else None))

    if effective_total > max_limit and anchor is not None:
        yield Finding(
            code="hsa_over_limit",
            severity="warning",
            category="consistency",
            title=f"HSA contributions of {_money(effective_total)} exceed the {ctx.tax_year} limit",
            detail=(
                f"Combined HSA contributions ({_money(effective_total)}) exceed the {ctx.tax_year} "
                f"{plan_label} statutory maximum including catch-up ({_money(max_limit)}). "
                "Excess HSA contributions are subject to a 6% annual excise tax unless withdrawn "
                "before the filing deadline."
            ),
            suggested_action=(
                "Verify Form 5498-SA Box 3 and W-2 Box 12 Code W, and confirm whether family HDHP "
                "coverage or catch-up eligibility applies on Form 8889."
            ),
            entity_type="document",
            entity_id=anchor["id"],
            key=f"hsa:{ctx.tax_year}",
        )

    if docs_5498 and total_w2_code_w > total_5498 + 1.0:
        yield Finding(
            code="hsa_w2_5498_mismatch",
            severity="warning",
            category="consistency",
            title=(
                f"W-2 HSA contributions ({_money(total_w2_code_w)}) exceed Form 5498-SA "
                f"({_money(total_5498)})"
            ),
            detail=(
                "Form 5498-SA Box 3 should include all employer and payroll-deducted HSA "
                "contributions reported in W-2 Box 12 Code W. A lower 5498-SA total often means "
                "a second HSA custodian statement is missing or some payroll deferrals posted in "
                "an adjacent year."
            ),
            suggested_action="Reconcile W-2 Box 12 Code W against all 5498-SA forms for Form 8889.",
            entity_type="document",
            entity_id=docs_5498[0]["id"],
            key=f"hsa_mismatch:{ctx.tax_year}",
        )


@evaluator
def excess_social_security_tax(ctx: Context):
    """Detect Social Security tax withheld above the annual IRS wage base across W-2s."""
    w2s = _verified_docs(ctx.conn, ctx.tax_year, ("W-2",))
    if not w2s:
        return

    wage_base = _nearest_year_value(SS_WAGE_BASE, ctx.tax_year)
    max_ss_tax = round(wage_base * 0.062, 2)
    total_ss_tax = round(sum(_num(d["fields"], "social_security_tax_box4") for d in w2s), 2)

    if total_ss_tax <= max_ss_tax + 1.0:
        return

    excess = round(total_ss_tax - max_ss_tax, 2)
    if len(w2s) >= 2:
        yield Finding(
            code="excess_social_security_tax",
            severity="warning",
            category="consistency",
            title=f"Excess Social Security tax withheld: {_money(excess)} credit (Schedule 3 Line 11)",
            detail=(
                f"Across {len(w2s)} verified W-2s, Box 4 Social Security tax totals "
                f"{_money(total_ss_tax)}, which is {_money(excess)} above the {ctx.tax_year} "
                f"statutory cap of {_money(max_ss_tax)} (6.2% of {_money(wage_base)}). When "
                "working for two or more employers, the excess is refundable on Schedule 3 Line 11."
            ),
            suggested_action=(
                "Confirm each W-2 Box 4 figure and claim the excess as a credit on Schedule 3 Line 11 "
                "(Note: on a joint return, the cap applies per spouse individually)."
            ),
            key=f"excess_ss:{ctx.tax_year}",
        )
    else:
        yield Finding(
            code="excess_social_security_tax",
            severity="warning",
            category="consistency",
            title=f"Single W-2 over-withheld Social Security tax by {_money(excess)}",
            detail=(
                f"Box 4 Social Security tax ({_money(total_ss_tax)}) exceeds the {ctx.tax_year} "
                f"cap of {_money(max_ss_tax)} on a single employer's W-2. Excess withholding from "
                "one employer cannot be claimed on Schedule 3 Line 11."
            ),
            suggested_action=(
                "Verify Box 4 against the source W-2; if accurate, request a refund and corrected "
                "Form W-2c from the employer (or file Form 843 if they refuse)."
            ),
            entity_type="document",
            entity_id=w2s[0]["id"],
            key=f"excess_ss:{ctx.tax_year}",
        )


@evaluator
def additional_medicare_and_niit(ctx: Context):
    """Alert when wages or estimated income cross Form 8959 (0.9%) or Form 8960 (3.8%) thresholds."""
    profile = _load_profile(ctx.conn, ctx.tax_year)
    filing_status = profile.get("filing_status") or "married_filing_jointly"
    threshold = MEDICARE_NIIT_THRESHOLDS.get(filing_status, 250_000.0)

    docs = _verified_docs(ctx.conn, ctx.tax_year)
    if not docs:
        return

    w2s = [d for d in docs if d["doc_type"] == "W-2"]
    w2_medicare_wages = [
        _num(d["fields"], "medicare_wages_box5") or _num(d["fields"], "wages_box1")
        for d in w2s
    ]
    total_medicare_wages = round(sum(w2_medicare_wages), 2)

    if total_medicare_wages > threshold:
        excess = round(total_medicare_wages - threshold, 2)
        est_tax = round(excess * 0.009, 2)
        split_note = ""
        if len(w2s) >= 2 and all(w <= 200_000.0 for w in w2_medicare_wages):
            split_note = (
                " Because no single W-2 exceeded $200,000, employers likely did not withhold the "
                "extra 0.9% — expect a balance due on Form 8959."
            )
        yield Finding(
            code="additional_medicare_tax",
            severity="warning",
            category="consistency",
            title=f"Additional Medicare Tax (Form 8959) applies: ~{_money(est_tax)}",
            detail=(
                f"Combined Medicare wages of {_money(total_medicare_wages)} exceed the "
                f"{_money(threshold)} threshold for {filing_status.replace('_', ' ')} by "
                f"{_money(excess)} (0.9% Additional Medicare Tax ≈ {_money(est_tax)}).{split_note}"
            ),
            suggested_action="Ensure Form 8959 is included and compare Box 6 Medicare tax withheld.",
            key=f"addl_medicare:{ctx.tax_year}",
        )

    # Estimate Net Investment Income (Form 8960) and visible gross income.
    investment_income = 0.0
    ordinary_income = sum(_num(d["fields"], "wages_box1") for d in w2s)

    for d in docs:
        dt = d["doc_type"]
        f = d["fields"]
        if dt == "1099-INT":
            investment_income += _num(f, "interest_income_box1")
        elif dt == "1099-DIV":
            investment_income += _num(f, "total_ordinary_dividends_box1a")
            investment_income += _num(f, "total_capital_gain_dist_box2a")
        elif dt in ("1099-B", "1099-DA"):
            for p_key, b_key in (
                ("short_term_proceeds", "short_term_cost_basis"),
                ("long_term_proceeds", "long_term_cost_basis"),
            ):
                p, b = f.get(p_key), f.get(b_key)
                if isinstance(p, (int, float)) and isinstance(b, (int, float)):
                    investment_income += p - b
        elif dt == "1099-NEC":
            ordinary_income += _num(f, "nonemployee_compensation_box1")
        elif dt == "1099-MISC":
            ordinary_income += _num(f, "rents_box1") + _num(f, "other_income_box3")
        elif dt == "1099-R":
            taxable = f.get("taxable_amount_box2a")
            ordinary_income += float(taxable) if isinstance(taxable, (int, float)) else _num(f, "gross_distribution_box1")
        elif dt == "K-1":
            ordinary_income += max(0.0, _num(f, "ordinary_business_income"))
            investment_income += _num(f, "interest_income") + _num(f, "dividend_income")
            investment_income += max(0.0, _num(f, "rental_real_estate_income"))

    crypto = ctx.current.get("crypto", {})
    crypto_net_gain = (
        crypto.get("short_term", {}).get("gain", 0.0)
        + crypto.get("long_term", {}).get("gain", 0.0)
    )
    if crypto_net_gain > 0:
        investment_income += crypto_net_gain
    ordinary_income += crypto.get("income_total", 0.0)

    investment_income = round(max(0.0, investment_income), 2)
    estimated_magi = round(ordinary_income + investment_income, 2)

    if estimated_magi > threshold and investment_income > 0:
        niit_base = round(min(investment_income, estimated_magi - threshold), 2)
        est_niit = round(niit_base * 0.038, 2)
        yield Finding(
            code="niit_threshold",
            severity="warning",
            category="consistency",
            title=f"Net Investment Income Tax (Form 8960) likely applies: ~{_money(est_niit)}",
            detail=(
                f"Estimated income ({_money(estimated_magi)}) exceeds the {_money(threshold)} "
                f"NIIT threshold with {_money(investment_income)} in net investment income "
                f"(3.8% on {_money(niit_base)} ≈ {_money(est_niit)})."
            ),
            suggested_action=(
                "Include Form 8960 when filing and confirm whether pre-tax deductions (401(k), HSA) "
                "or capital losses reduce final MAGI or net investment income."
            ),
            key=f"niit:{ctx.tax_year}",
        )


@evaluator
def payment_date_outside_tax_year(ctx: Context):
    """Cash-basis check: property tax, charitable, and vehicle purchase dates must match tax_year."""
    checks = (
        ("property_tax_statement", "payment_date", "Property tax payment"),
        ("charitable_receipt", "donation_date", "Charitable donation"),
        ("vehicle_purchase", "purchase_date", "Vehicle purchase"),
    )
    docs = _verified_docs(ctx.conn, ctx.tax_year, tuple(c[0] for c in checks))
    field_by_type = {dt: (field_key, label) for dt, field_key, label in checks}

    for doc in docs:
        field_key, label = field_by_type[doc["doc_type"]]
        raw_date = doc["fields"].get(field_key)
        paid_year = _extract_year(raw_date)
        if paid_year is None or paid_year == ctx.tax_year:
            continue

        yield Finding(
            code="payment_date_wrong_year",
            severity="warning",
            category="consistency",
            title=f"{label} date ({raw_date}) falls in {paid_year}, not {ctx.tax_year}",
            detail=(
                f"{doc['original_filename']} shows a {field_key.replace('_', ' ')} of {raw_date}. "
                f"Under IRS cash-basis rules, payments are generally deductible only in the "
                f"calendar year actually paid ({paid_year}), not {ctx.tax_year}."
            ),
            suggested_action=(
                f"Confirm the actual payment date. If paid in {paid_year}, move this document to "
                f"your {paid_year} tax year instead of claiming it in {ctx.tax_year}."
            ),
            entity_type="document",
            entity_id=doc["id"],
            key=f"payment_year:{doc['id']}",
        )


@evaluator
def form_1099r_distribution_codes(ctx: Context):
    """Flag Form 1099-R Box 7 codes that affect prior-year returns (Code P) or penalties (Code 1)."""
    docs = _verified_docs(ctx.conn, ctx.tax_year, ("1099-R",))
    for doc in docs:
        raw_code = doc["fields"].get("distribution_codes_box7")
        codes = _box7_codes(raw_code)
        if not codes:
            continue

        issuer = f" from {doc['source']}" if doc.get("source") else ""
        if "P" in codes:
            yield Finding(
                code="form_1099r_code_p",
                severity="warning",
                category="consistency",
                title=f"1099-R Box 7 Code P{issuer} is taxable in {ctx.tax_year - 1}",
                detail=(
                    f"Box 7 code '{raw_code}' includes Code P (excess contribution/deferral plus "
                    f"earnings taxable in the prior year). Even though this form was issued for "
                    f"{ctx.tax_year}, the taxable earnings generally belong on your {ctx.tax_year - 1} "
                    "return."
                ),
                suggested_action=(
                    f"Verify whether those earnings were already reported on your {ctx.tax_year - 1} "
                    f"return; if not, you may need to amend {ctx.tax_year - 1} (Form 1040-X)."
                ),
                entity_type="document",
                entity_id=doc["id"],
                key=f"1099r_code_p:{doc['id']}",
            )

        taxable = _num(doc["fields"], "taxable_amount_box2a") or _num(doc["fields"], "gross_distribution_box1")
        if "1" in codes and taxable > 0:
            yield Finding(
                code="form_1099r_early_distribution",
                severity="warning",
                category="consistency",
                title=f"1099-R Box 7 Code 1{issuer}: early distribution ({_money(taxable)})",
                detail=(
                    f"Box 7 code '{raw_code}' indicates an early retirement distribution with no "
                    "known exception. This typically triggers a 10% additional tax on Form 5329 "
                    "unless an IRS exception or timely 60-day rollover applies."
                ),
                suggested_action=(
                    "Confirm whether a rollover or Form 5329 penalty exception applies before filing."
                ),
                entity_type="document",
                entity_id=doc["id"],
                key=f"1099r_code_1:{doc['id']}",
            )


@evaluator
def mortgage_interest_without_1098(ctx: Context):
    """A property with a mortgage but no 1098 filed against it."""
    profile_row = ctx.conn.execute(
        "SELECT profile_json FROM tax_years WHERE year = ?", (ctx.tax_year,)
    ).fetchone()
    if not profile_row:
        return
    try:
        profile = json.loads(profile_row["profile_json"])
    except ValueError:
        return

    filed_1098 = ctx.conn.execute(
        "SELECT COUNT(*) c FROM documents WHERE tax_year = ? AND doc_type = '1098' "
        "AND status = 'verified'",
        (ctx.tax_year,),
    ).fetchone()["c"]

    expected = 0
    if (profile.get("primary_home") or {}).get("has_mortgage"):
        expected += 1
    expected += sum(1 for r in profile.get("rentals", []) if r.get("has_mortgage"))

    if expected and filed_1098 < expected:
        yield Finding(
            code="missing_1098",
            severity="blocker",
            category="consistency",
            title=f"{expected - filed_1098} mortgage interest statement(s) missing",
            detail=(
                f"Your profile lists {expected} mortgaged propert"
                f"{'y' if expected == 1 else 'ies'} but only {filed_1098} verified 1098"
                f"{'' if filed_1098 == 1 else 's'} are filed. Mortgage interest is usually "
                "one of the largest deductions on the return."
            ),
            suggested_action="Download the missing 1098 from your servicer.",
            key="missing_1098",
        )


@evaluator
def rental_1098_also_claimed_as_expense(ctx: Context):
    """Mortgage interest claimed twice — once from the 1098, once as a transaction."""
    manual = ctx.conn.execute(
        "SELECT COUNT(*) n, COALESCE(SUM(amount), 0) total FROM transactions "
        "WHERE tax_year = ? AND category = 'mortgage_interest' AND user_verified = 1 "
        "AND excluded = 0",
        (ctx.tax_year,),
    ).fetchone()

    if not manual["n"]:
        return

    has_1098 = ctx.conn.execute(
        "SELECT COUNT(*) c FROM documents WHERE tax_year = ? AND doc_type = '1098' "
        "AND status = 'verified'",
        (ctx.tax_year,),
    ).fetchone()["c"]

    if has_1098:
        yield Finding(
            code="mortgage_interest_double_counted",
            severity="blocker",
            category="rental",
            title="Mortgage interest may be counted twice",
            detail=(
                f"{manual['n']} transaction(s) totaling {_money(manual['total'])} are "
                "categorized as mortgage interest, and a 1098 is also on file. Schedule E "
                "line 12 should come from the 1098, not from bank transactions."
            ),
            suggested_action=(
                "Recategorize those transactions, or exclude them, so the interest is "
                "claimed once."
            ),
            key="mortgage_double_count",
        )


# =======================================================================
# Rental
# =======================================================================

@evaluator
def unverified_rental_transactions(ctx: Context):
    unverified = ctx.current.get("rental", {}).get("unverified_transactions", 0)
    if not unverified:
        return

    total = ctx.conn.execute(
        "SELECT COALESCE(SUM(amount), 0) t FROM transactions WHERE tax_year = ? "
        "AND user_verified = 0 AND excluded = 0",
        (ctx.tax_year,),
    ).fetchone()["t"]

    yield Finding(
        code="unverified_transactions",
        severity="blocker",
        category="rental",
        title=f"{unverified} rental transaction(s) are unconfirmed",
        detail=(
            f"{_money(total)} of expenses have a suggested category but no confirmation. "
            "None of it reaches your Schedule E totals yet."
        ),
        suggested_action="Work through the review queue on the rental expenses page.",
        key="unverified_transactions",
    )


@evaluator
def rental_missing_common_categories(ctx: Context):
    """A rental with no insurance or tax expense usually means a gap, not a saving."""
    expected = {
        "insurance": "insurance",
        "taxes": "property tax",
    }
    for label, data in ctx.current.get("rental", {}).get("properties", {}).items():
        categories = data.get("categories", {})
        if not categories:
            continue  # nothing imported yet; a different check covers that
        for code, human in expected.items():
            if categories.get(code, {}).get("total", 0) > 0:
                continue
            yield Finding(
                code="rental_missing_category",
                severity="warning",
                category="rental",
                title=f"{label} has no {human} expense recorded",
                detail=(
                    f"Most rentals carry {human} every year. Nothing is categorized under it "
                    "for this property."
                ),
                suggested_action=(
                    f"Check whether the {human} payment is in an export you have not imported, "
                    "or add it manually."
                ),
                key=f"rental_missing:{label}:{code}",
            )


@evaluator
def large_repair_might_be_capital(ctx: Context):
    """A four-figure repair is often an improvement, and the difference matters."""
    rows = ctx.conn.execute(
        "SELECT id, vendor, description, amount, transaction_date FROM transactions "
        "WHERE tax_year = ? AND category = 'repairs' AND user_verified = 1 "
        "AND excluded = 0 AND amount >= 2500",
        (ctx.tax_year,),
    ).fetchall()

    for row in rows:
        yield Finding(
            code="large_repair",
            severity="warning",
            category="rental",
            title=f"{_money(row['amount'])} repair from {row['vendor'] or 'an unnamed vendor'}",
            detail=(
                "A repair restores original condition and deducts this year. Work at this size "
                "is often a capital improvement instead, which is depreciated over years."
            ),
            suggested_action=(
                "If this replaced or upgraded something rather than fixing it, recategorize it "
                "as a capital improvement."
            ),
            entity_type="transaction",
            entity_id=row["id"],
            key=f"large_repair:{row['id']}",
        )


# =======================================================================
# Crypto
# =======================================================================

@evaluator
def crypto_missing_prices(ctx: Context):
    rows = ctx.conn.execute(
        "SELECT COUNT(*) c FROM crypto_transactions WHERE tax_year = ? AND needs_price = 1",
        (ctx.tax_year,),
    ).fetchone()
    if not rows["c"]:
        return

    yield Finding(
        code="crypto_missing_price",
        severity="blocker",
        category="crypto",
        title=f"{rows['c']} crypto transaction(s) have no USD value",
        detail=(
            "Some exports, Kraken ledgers in particular, omit USD values. Without them a gain "
            "cannot be computed, and the app will not guess a price."
        ),
        suggested_action="Enter the value for each flagged transaction, then recompute.",
        key="crypto_missing_price",
    )


@evaluator
def crypto_unmatched_transfers(ctx: Context):
    rows = ctx.conn.execute(
        "SELECT id, kind, asset, quantity, occurred_at FROM crypto_transactions "
        "WHERE tax_year = ? AND kind IN ('transfer_in','transfer_out') "
        "AND transfer_match_id IS NULL",
        (ctx.tax_year,),
    ).fetchall()

    for row in rows:
        outgoing = row["kind"] == "transfer_out"
        yield Finding(
            code="unmatched_transfer",
            severity="blocker",
            category="crypto",
            title=(
                f"Unpaired transfer {'out of' if outgoing else 'into'} "
                f"{row['quantity']:g} {row['asset']}"
            ),
            detail=(
                "An unpaired transfer out looks like a sale, and an unpaired transfer in has no "
                "cost basis behind it. Either way the gain will be wrong."
                if outgoing else
                "This deposit has no matching withdrawal from an account you own, so there is no "
                "basis behind it. It would be treated as zero-basis on sale."
            ),
            suggested_action=(
                "Pair it with the other side on the crypto page, or reclassify it if it really "
                "was a sale or a gift."
            ),
            entity_type="crypto_transaction",
            entity_id=row["id"],
            key=f"unmatched_transfer:{row['id']}",
        )


@evaluator
def crypto_zero_basis_disposals(ctx: Context):
    rows = ctx.conn.execute(
        "SELECT id, asset, quantity, proceeds_usd, disposed_at FROM crypto_disposals "
        "WHERE tax_year = ? AND cost_basis_usd = 0 AND proceeds_usd > 0",
        (ctx.tax_year,),
    ).fetchall()

    for row in rows:
        yield Finding(
            code="zero_basis_disposal",
            severity="warning",
            category="crypto",
            title=f"{row['quantity']:g} {row['asset']} sold with no cost basis",
            detail=(
                f"The full {_money(row['proceeds_usd'])} is being reported as gain because no "
                "acquisition was found for this asset. That overstates your tax."
            ),
            suggested_action=(
                "Import the account where you originally bought it, including prior years."
            ),
            entity_type="crypto_disposal",
            entity_id=row["id"],
            key=f"zero_basis:{row['id']}",
        )


@evaluator
def crypto_unreviewed(ctx: Context):
    count = ctx.conn.execute(
        "SELECT COUNT(*) c FROM crypto_transactions WHERE tax_year = ? AND user_verified = 0",
        (ctx.tax_year,),
    ).fetchone()["c"]
    if not count:
        return

    yield Finding(
        code="crypto_unreviewed",
        severity="warning",
        category="crypto",
        title=f"{count} crypto transaction(s) have not been reviewed",
        detail=(
            "Parsers classify each row from the export's own labels, which are not always right, "
            "especially for conversions and DeFi activity."
        ),
        suggested_action="Skim the transaction list and confirm the classifications.",
        key="crypto_unreviewed",
    )


@evaluator
def crypto_reported_but_no_1099b_match(ctx: Context):
    """Crypto proceeds far below a broker 1099-B suggests a missing export."""
    crypto = ctx.current.get("crypto", {})
    crypto_proceeds = crypto["short_term"]["proceeds"] + crypto["long_term"]["proceeds"]
    if crypto_proceeds > 0:
        return

    has_activity = ctx.conn.execute(
        "SELECT COUNT(*) c FROM crypto_transactions WHERE tax_year = ?", (ctx.tax_year,)
    ).fetchone()["c"]
    if not has_activity:
        return

    sales = ctx.conn.execute(
        "SELECT COUNT(*) c FROM crypto_transactions WHERE tax_year = ? "
        "AND kind IN ('sell','trade','spend')",
        (ctx.tax_year,),
    ).fetchone()["c"]
    if not sales:
        return

    yield Finding(
        code="crypto_not_computed",
        severity="blocker",
        category="crypto",
        title="Crypto sales are recorded but no gains have been computed",
        detail=(
            f"{sales} disposition(s) are in the ledger but the cost basis has not been rebuilt, "
            "so Form 8949 would come out empty."
        ),
        suggested_action="Run the recompute on the crypto page.",
        key="crypto_not_computed",
    )


# =======================================================================
# Runner
# =======================================================================

def run_all(conn: sqlite3.Connection, tax_year: int) -> list[Finding]:
    ctx = Context(
        conn=conn,
        tax_year=tax_year,
        prior=snap.load(conn, tax_year - 1),
        current=snap.build(conn, tax_year),
    )

    findings: list[Finding] = []
    for evaluate in REGISTRY:
        try:
            findings.extend(evaluate(ctx))
        except Exception as exc:  # one broken check must not hide the others
            findings.append(Finding(
                code="evaluator_error",
                severity="info",
                category="system",
                title=f"A check could not run: {evaluate.__name__}",
                detail=str(exc),
                key=f"error:{evaluate.__name__}",
            ))
    return findings
