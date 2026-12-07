"""Gather everything the package needs, in the order TurboTax asks for it.

This module reads; it never computes tax. Figures come from what the user has
already verified in M1-M3 and from the deterministic engines behind them. If a
number is not verified, it does not appear here — it appears in the outstanding
issues section instead.
"""
from __future__ import annotations

import json
import sqlite3

import carryforwards as cf
import expenses
from crypto.basis import summary as crypto_summary
from issues import engine as issues_engine
from models import schedule_e

# The order TurboTax walks you through a return. Sections render in this order
# so the packet reads top to bottom alongside the interview.
SECTION_ORDER = [
    "personal",
    "filed_returns",
    "wages",
    "interest_dividends",
    "capital_gains",
    "other_income",
    "rental",
    "home",
    "hsa",
    "health_coverage",
    "carryforwards",
    "foreign_reporting",
    "estimated_payments",
]

# Which extracted fields matter per form, and what to call them on the packet.
FIELD_LABELS = {
    "tax_return_federal": [
        ("filing_status", "Filing status"),
        ("adjusted_gross_income", "Line 11 — Adjusted Gross Income (AGI)"),
        ("taxable_income", "Line 15 — Taxable income"),
        ("total_tax", "Line 24 — Total tax"),
        ("total_payments", "Line 33 — Total payments"),
        ("refund_amount", "Line 35a — Refund"),
        ("amount_owed", "Line 37 — Amount owed"),
        ("filed_date", "Filed date"),
    ],
    "tax_return_state": [
        ("state", "State"),
        ("adjusted_gross_income", "State AGI"),
        ("total_tax", "Total state tax"),
        ("refund_amount", "State refund"),
        ("amount_owed", "State amount owed"),
        ("filed_date", "Filed date"),
    ],
    "irs_transcript": [
        ("transcript_type", "Transcript type"),
        ("adjusted_gross_income", "AGI per IRS transcript"),
        ("total_tax", "Total tax per IRS transcript"),
        ("account_balance", "Account balance"),
    ],
    "W-2": [
        ("wages_box1", "Box 1 — Wages, tips, other compensation"),
        ("federal_tax_withheld_box2", "Box 2 — Federal income tax withheld"),
        ("social_security_wages_box3", "Box 3 — Social security wages"),
        ("social_security_tax_box4", "Box 4 — Social security tax withheld"),
        ("medicare_wages_box5", "Box 5 — Medicare wages and tips"),
        ("medicare_tax_box6", "Box 6 — Medicare tax withheld"),
        ("box12_d_401k", "Box 12 Code D — Traditional 401(k) deferrals"),
        ("box12_aa_roth_401k", "Box 12 Code AA — Designated Roth 401(k)"),
        ("box12_w_employer_hsa", "Box 12 Code W — Employer HSA contributions"),
        ("box12_c_group_term_life", "Box 12 Code C — Group-term life insurance"),
        ("box12_dd_health_coverage", "Box 12 Code DD — Employer health coverage cost"),
        ("state_wages_box16", "Box 16 — State wages"),
        ("state_tax_box17", "Box 17 — State income tax"),
    ],
    "paystub": [
        ("statement_month", "Pay period month"),
        ("gross_pay_ytd", "YTD gross wages"),
        ("federal_tax_withheld_ytd", "YTD federal tax withheld"),
        ("state_tax_withheld_ytd", "YTD state tax withheld"),
        ("pre_tax_retirement_ytd", "YTD pre-tax retirement"),
        ("hsa_contributions_ytd", "YTD HSA contributions"),
    ],
    "monthly_brokerage_statement": [
        ("statement_month", "Statement month"),
        ("short_term_gain_loss_ytd", "YTD short-term realized gain/loss"),
        ("long_term_gain_loss_ytd", "YTD long-term realized gain/loss"),
        ("ordinary_dividends_ytd", "YTD ordinary dividends"),
        ("qualified_dividends_ytd", "YTD qualified dividends"),
        ("interest_income_ytd", "YTD interest income"),
        ("unrealized_gain_loss", "Unrealized gain/loss"),
    ],
    "in_form16": [
        ("assessment_year", "Assessment year"),
        ("gross_salary", "Gross salary"),
        ("standard_deduction", "Standard deduction"),
        ("chapter_via_deductions", "Chapter VI-A deductions"),
        ("net_taxable_income", "Net taxable income"),
        ("tds_deducted", "TDS deducted"),
    ],
    "in_ais_26as": [
        ("assessment_year", "Assessment year"),
        ("salary_income", "Salary income"),
        ("interest_income", "Interest income"),
        ("dividend_income", "Dividend income"),
        ("tds_total", "Total TDS"),
        ("advance_tax_paid", "Advance tax paid"),
    ],
    "in_capital_gains": [
        ("statement_month", "Statement month"),
        ("short_term_gain_loss", "Short-term capital gain/loss"),
        ("long_term_gain_loss", "Long-term capital gain/loss"),
        ("dividend_income", "Dividend income"),
    ],
    "in_itr": [
        ("itr_form", "ITR form"),
        ("assessment_year", "Assessment year"),
        ("regime", "Tax regime"),
        ("total_income", "Total taxable income"),
        ("total_tax_liability", "Total tax liability"),
        ("total_taxes_paid", "Total taxes paid"),
    ],
    "1099-INT": [
        ("interest_income_box1", "Box 1 — Interest income"),
        ("early_withdrawal_penalty_box2", "Box 2 — Early withdrawal penalty"),
        ("federal_tax_withheld_box4", "Box 4 — Federal income tax withheld"),
        ("tax_exempt_interest_box8", "Box 8 — Tax-exempt interest"),
    ],
    "1099-DIV": [
        ("total_ordinary_dividends_box1a", "Box 1a — Total ordinary dividends"),
        ("qualified_dividends_box1b", "Box 1b — Qualified dividends"),
        ("total_capital_gain_dist_box2a", "Box 2a — Total capital gain distributions"),
        ("federal_tax_withheld_box4", "Box 4 — Federal income tax withheld"),
        ("foreign_tax_paid_box7", "Box 7 — Foreign tax paid"),
    ],
    "1099-B": [
        ("short_term_proceeds", "Short-term proceeds"),
        ("short_term_cost_basis", "Short-term cost basis"),
        ("long_term_proceeds", "Long-term proceeds"),
        ("long_term_cost_basis", "Long-term cost basis"),
        ("wash_sale_disallowed", "Wash sale loss disallowed"),
        ("federal_tax_withheld", "Federal income tax withheld"),
    ],
    "1099-DA": [
        ("short_term_proceeds", "Short-term digital asset proceeds"),
        ("short_term_cost_basis", "Short-term digital asset cost basis"),
        ("long_term_proceeds", "Long-term digital asset proceeds"),
        ("long_term_cost_basis", "Long-term digital asset cost basis"),
        ("basis_reported_to_irs", "Basis reported to IRS"),
        ("federal_tax_withheld_box4", "Box 4 — Federal income tax withheld"),
    ],
    "1099-NEC": [("nonemployee_compensation_box1", "Box 1 — Nonemployee compensation")],
    "1099-MISC": [
        ("rents_box1", "Box 1 — Rents"),
        ("other_income_box3", "Box 3 — Other income"),
    ],
    "1099-R": [
        ("gross_distribution_box1", "Box 1 — Gross distribution"),
        ("taxable_amount_box2a", "Box 2a — Taxable amount"),
        ("federal_tax_withheld_box4", "Box 4 — Federal income tax withheld"),
        ("distribution_codes_box7", "Box 7 — Distribution code(s)"),
    ],
    "K-1": [
        ("ownership_percentage", "Ending ownership percentage"),
        ("ordinary_business_income", "Box 1 — Ordinary business income (loss)"),
        ("rental_real_estate_income", "Box 2 — Net rental real estate income (loss)"),
        ("interest_income", "Box 5 — Interest income"),
        ("dividend_income", "Box 6 — Dividend income"),
        ("self_employment_earnings_box14", "Box 14 — Self-employment earnings"),
        ("distributions_box19", "Box 19 — Distributions"),
        ("qbi_income_box20_z", "Box 20 Code Z — Section 199A QBI"),
        ("ending_capital_account", "Ending capital account"),
    ],
    "1098": [
        ("mortgage_interest_box1", "Box 1 — Mortgage interest received"),
        ("outstanding_principal_box2", "Box 2 — Outstanding mortgage principal"),
        ("points_paid_box6", "Box 6 — Points paid on purchase"),
        ("property_taxes_paid", "Real estate taxes paid from escrow"),
    ],
    "1098-E": [("student_loan_interest_box1", "Box 1 — Student loan interest")],
    "property_tax_statement": [("total_tax_paid", "Total property tax paid")],
    "charitable_receipt": [
        ("organization_name", "Organization"),
        ("donation_date", "Donation date"),
        ("donation_amount", "Donation amount"),
        ("donation_type", "Donation type"),
        ("tax_deductible", "Tax-deductible (501(c)(3))"),
    ],
    "vehicle_purchase": [
        ("make_model", "Vehicle"),
        ("purchase_date", "Purchase date"),
        ("sale_price", "Sale price"),
        ("sales_tax_paid", "Sales tax paid"),
        ("vin", "VIN"),
    ],
    "foreign_account_statement": [
        ("institution_name", "Foreign institution"),
        ("country", "Country"),
        ("max_value_usd", "Maximum balance (USD — FBAR)"),
        ("year_end_value_usd", "Year-end balance (USD)"),
        ("interest_earned_usd", "Interest earned (USD)"),
    ],
    "5498-SA": [
        ("employee_contributions_box2", "Box 2 — Contributions made this year"),
        ("total_contributions_box3", "Box 3 — Total contributions for the year"),
        ("fair_market_value_box5", "Box 5 — Fair market value"),
    ],
    "1099-SA": [
        ("gross_distribution_box1", "Box 1 — Gross distribution"),
        ("distribution_code_box3", "Box 3 — Distribution code"),
    ],
    "1095-A": [
        ("annual_premium", "Annual premium"),
        ("annual_slcsp_premium", "Annual SLCSP premium"),
        ("annual_advance_ptc", "Annual advance premium tax credit"),
    ],
}

# Which packet section each form belongs to.
SECTION_FOR_DOC = {
    "tax_return_federal": "filed_returns",
    "tax_return_state": "filed_returns",
    "irs_transcript": "filed_returns",
    "W-2": "wages",
    "paystub": "wages",
    "monthly_brokerage_statement": "capital_gains",
    "1099-INT": "interest_dividends",
    "1099-DIV": "interest_dividends",
    "1099-B": "capital_gains",
    "1099-DA": "capital_gains",
    "in_form16": "wages",
    "in_ais_26as": "other_income",
    "in_capital_gains": "capital_gains",
    "in_itr": "filed_returns",
    "1099-NEC": "other_income",
    "1099-MISC": "other_income",
    "1099-R": "other_income",
    "K-1": "other_income",
    "1098": "home",
    "1098-E": "other_income",
    "property_tax_statement": "home",
    "charitable_receipt": "home",
    "vehicle_purchase": "home",
    "foreign_account_statement": "foreign_reporting",
    "5498-SA": "hsa",
    "1099-SA": "hsa",
    "1095-A": "health_coverage",
}

SECTION_TITLES = {
    "personal": "Personal information",
    "filed_returns": "Filed tax returns & IRS transcripts",
    "wages": "Wages (W-2)",
    "interest_dividends": "Interest and dividends",
    "capital_gains": "Investment sales and capital gains",
    "other_income": "Other income",
    "rental": "Rental property",
    "home": "Homeownership deductions",
    "hsa": "Health savings account",
    "health_coverage": "Health coverage",
    "carryforwards": "Loss carryforwards (prior & next year)",
    "foreign_reporting": "Foreign accounts and FBAR",
    "estimated_payments": "Estimated tax payments",
}

# Where each section lives in the TurboTax interview, for the checklist.
TURBOTAX_SCREEN = {
    "filed_returns": "Prior-Year Filed Return Archive (Form 1040 / State / IRS Transcript)",
    "wages": "Wages & Income → Job (W-2)",
    "interest_dividends": "Wages & Income → Interest and Dividends",
    "capital_gains": "Wages & Income → Investments and Savings",
    "other_income": "Wages & Income → Other Common Income",
    "rental": "Wages & Income → Rental Properties and Royalties",
    "home": "Deductions & Credits → Your Home",
    "hsa": "Deductions & Credits → Medical → HSA, MSA Contributions",
    "health_coverage": "Deductions & Credits → Medical → Affordable Care Act",
    "carryforwards": "Wages & Income / Carryovers → Prior-Year Unallowed Losses",
    "foreign_reporting": "Wages & Income → Interest and Dividends → Schedule B Part III / FinCEN 114 (FBAR)",
    "estimated_payments": "Deductions & Credits → Estimates and Other Taxes Paid",
}

FILING_STATUS_LABELS = {
    "single": "Single",
    "married_filing_jointly": "Married filing jointly",
    "married_filing_separately": "Married filing separately",
    "head_of_household": "Head of household",
    "qualifying_surviving_spouse": "Qualifying surviving spouse",
    "individual_below_60": "Individual (below 60 yrs)",
    "senior_citizen_60_80": "Senior citizen (60 – 80 yrs)",
    "super_senior_80_plus": "Super senior (80+ yrs)",
    "huf": "Hindu Undivided Family (HUF)",
}


def collect(conn: sqlite3.Connection, tax_year: int) -> dict:
    """Everything the package renders from, assembled once."""
    profile = _profile(conn, tax_year)
    sections = {key: [] for key in SECTION_ORDER}

    sections["personal"].append({
        "label": "Filing status",
        "entries": [
            ("Filing status", FILING_STATUS_LABELS.get(profile.get("filing_status"), "—")),
            ("Tax year", str(tax_year)),
        ],
    })

    for doc in _verified_documents(conn, tax_year):
        section = SECTION_FOR_DOC.get(doc["doc_type"])
        if not section:
            continue
        entries = []
        for field, label in FIELD_LABELS.get(doc["doc_type"], []):
            value = doc["fields"].get(field)
            if value in (None, ""):
                continue
            formatted = f"{value:g}%" if field.endswith("_percentage") and isinstance(value, (int, float)) else _format(value)
            entries.append((label, formatted))
        if entries:
            sections[section].append({
                "label": f"{doc['doc_type']}{f' — {doc[chr(39)+chr(39)]}' if False else ''}"
                         + (f" — {doc['source']}" if doc["source"] else ""),
                "document_id": doc["id"],
                "entries": entries,
            })

    rental = _rental(conn, tax_year)
    for block in rental["blocks"]:
        sections["rental"].append(block)

    depreciation = cf.depreciation_summary(conn, tax_year)
    for prop_label, depr_total in depreciation["by_property"].items():
        if depr_total > 0:
            sections["rental"].append({
                "label": f"Depreciation (Line 18) — {prop_label}",
                "entries": [("Current-year MACRS depreciation", _format(depr_total))],
            })

    crypto = _crypto(conn, tax_year)
    for block in crypto["blocks"]:
        sections["capital_gains"].append(block)
    for block in crypto["income_blocks"]:
        sections["other_income"].append(block)

    carryforwards_data = cf.carryforward_summary(conn, tax_year)
    for item in carryforwards_data["items"]:
        kind_label = cf.CARRYFORWARD_KINDS[item["kind"]][0]
        title = f"{kind_label} — {item['activity_name']}" if item["activity_name"] else kind_label
        sections["carryforwards"].append({
            "label": title,
            "entries": [
                ("Prior unallowed balance", _format(item["prior_unallowed"])),
                ("Current-year addition / adjustment", _format(item["current_year_change"])),
                ("Allowed this year", _format(item["allowed_this_year"])),
                ("Ending carryforward to next year", _format(item["ending_balance"])),
            ],
        })

    if profile.get("has_foreign_accounts"):
        countries = [c.strip() for c in profile.get("foreign_account_countries", []) if c and c.strip()]
        sections["foreign_reporting"].insert(0, {
            "label": "Schedule B Part III & FinCEN Form 114 (FBAR)",
            "entries": [
                ("Foreign financial accounts held", "Yes"),
                ("Countries", ", ".join(countries) if countries else "See statements"),
                ("FBAR note", "File FinCEN Form 114 separately if aggregate foreign balances exceeded $10,000 at any time"),
            ],
        })

    return {
        "tax_year": tax_year,
        "profile": profile,
        "sections": sections,
        "rental": rental,
        "depreciation": depreciation,
        "carryforwards": carryforwards_data,
        "crypto": crypto,
        "readiness": issues_engine.readiness(conn, tax_year),
        "open_issues": issues_engine.list_issues(conn, tax_year, status="open"),
        "documents": _verified_documents(conn, tax_year),
    }


def _profile(conn: sqlite3.Connection, tax_year: int) -> dict:
    row = conn.execute(
        "SELECT profile_json FROM tax_years WHERE year = ?", (tax_year,)
    ).fetchone()
    if not row:
        return {}
    try:
        return json.loads(row["profile_json"])
    except ValueError:
        return {}


def _verified_documents(conn: sqlite3.Connection, tax_year: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, doc_type, source, original_filename, file_path, extracted_json "
        "FROM documents WHERE tax_year = ? AND status = 'verified' "
        "ORDER BY doc_type, source",
        (tax_year,),
    ).fetchall()

    out = []
    for row in rows:
        try:
            fields = json.loads(row["extracted_json"] or "{}")
        except ValueError:
            fields = {}
        out.append({
            "id": row["id"],
            "doc_type": row["doc_type"],
            "source": row["source"],
            "original_filename": row["original_filename"],
            "file_path": row["file_path"],
            "fields": fields,
        })
    return out


def _rental(conn: sqlite3.Connection, tax_year: int) -> dict:
    properties = expenses.list_properties(conn, tax_year)
    blocks, per_property = [], []

    for prop in properties:
        summary = expenses.schedule_e_summary(conn, tax_year, prop["id"])
        improvements = expenses.capital_improvements(conn, tax_year, prop["id"])
        active = [line for line in summary["lines"] if line["count"] and line["line"]]

        if active:
            blocks.append({
                "label": f"Schedule E — {prop['label']}",
                "entries": [
                    (f"Line {line['line']} — {line['label']}", _format(line["total"]))
                    for line in active
                ] + [("Total expenses", _format(summary["total_deductible"]))],
            })

        per_property.append({
            "property": prop,
            "summary": summary,
            "improvements": improvements,
            "transactions": expenses.list_transactions(
                conn, tax_year, property_id=prop["id"], limit=5000
            )["transactions"],
        })

    return {"properties": per_property, "blocks": blocks}


def _crypto(conn: sqlite3.Connection, tax_year: int) -> dict:
    totals = crypto_summary(conn, tax_year)
    blocks, income_blocks = [], []

    if totals["short_term"]["count"] or totals["long_term"]["count"]:
        blocks.append({
            "label": "Crypto capital gains (Form 8949)",
            "entries": [
                ("Short-term proceeds", _format(totals["short_term"]["proceeds"])),
                ("Short-term cost basis", _format(totals["short_term"]["cost_basis"])),
                ("Short-term gain or loss", _format(totals["short_term"]["gain_loss"])),
                ("Long-term proceeds", _format(totals["long_term"]["proceeds"])),
                ("Long-term cost basis", _format(totals["long_term"]["cost_basis"])),
                ("Long-term gain or loss", _format(totals["long_term"]["gain_loss"])),
            ],
        })

    if totals["income_total"]:
        income_blocks.append({
            "label": "Crypto income (Schedule 1)",
            "entries": [
                (f"{entry['kind'].title()} — {entry['count']} receipt(s)", _format(entry["total"]))
                for entry in totals["income"]
            ] + [("Total ordinary income", _format(totals["income_total"]))],
        })

    return {"totals": totals, "blocks": blocks, "income_blocks": income_blocks}


def _format(value) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (int, float)):
        return f"${value:,.2f}"
    return str(value)


def transcription_lines(data: dict) -> list[dict]:
    """Flatten the packet into one row per figure to type into TurboTax."""
    lines = []
    for section in SECTION_ORDER:
        blocks = data["sections"].get(section, [])
        if not blocks or section == "personal":
            continue
        screen = TURBOTAX_SCREEN.get(section, SECTION_TITLES[section])
        for block in blocks:
            for label, value in block["entries"]:
                lines.append({
                    "screen": screen,
                    "source": block["label"],
                    "field": label,
                    "value": value,
                })
    return lines
