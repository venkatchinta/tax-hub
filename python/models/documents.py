"""Pydantic schemas per document type. These drive structured extraction."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

DOC_TYPES = [
    "W-2",
    "1099-B",
    "1099-DIV",
    "1099-INT",
    "1099-NEC",
    "1099-MISC",
    "1098",
    "1098-E",
    "1095-A",
    "5498-SA",
    "1099-SA",
    "property_tax_statement",
    "hoa_statement",
    "insurance_statement",
    "K-1",
    "unknown",
]

CATEGORY_FOR_DOC_TYPE = {
    "W-2": "income",
    "1099-B": "income",
    "1099-DIV": "income",
    "1099-INT": "income",
    "1099-NEC": "income",
    "1099-MISC": "income",
    "K-1": "income",
    "1098": "primary_home",
    "property_tax_statement": "primary_home",
    "hoa_statement": "rental",
    "insurance_statement": "rental",
    "5498-SA": "hsa",
    "1099-SA": "hsa",
    "1098-E": "other",
    "1095-A": "other",
    "unknown": "other",
}


class BaseDoc(BaseModel):
    payer_name: str | None = Field(None, description="Institution or employer issuing the form")
    recipient_name: str | None = None
    tax_year: int | None = None


class W2(BaseDoc):
    employer_ein: str | None = None
    wages_box1: float | None = Field(None, description="Box 1 wages, tips, other compensation")
    federal_tax_withheld_box2: float | None = None
    social_security_wages_box3: float | None = None
    social_security_tax_box4: float | None = None
    medicare_wages_box5: float | None = None
    medicare_tax_box6: float | None = None
    state: str | None = None
    state_wages_box16: float | None = None
    state_tax_box17: float | None = None


class Form1099B(BaseDoc):
    account_number: str | None = None
    short_term_proceeds: float | None = None
    short_term_cost_basis: float | None = None
    long_term_proceeds: float | None = None
    long_term_cost_basis: float | None = None
    federal_tax_withheld: float | None = None
    wash_sale_disallowed: float | None = None


class Form1099DIV(BaseDoc):
    total_ordinary_dividends_box1a: float | None = None
    qualified_dividends_box1b: float | None = None
    total_capital_gain_dist_box2a: float | None = None
    section_199a_dividends_box5: float | None = None
    foreign_tax_paid_box7: float | None = None
    federal_tax_withheld_box4: float | None = None


class Form1099INT(BaseDoc):
    interest_income_box1: float | None = None
    early_withdrawal_penalty_box2: float | None = None
    us_savings_bond_interest_box3: float | None = None
    federal_tax_withheld_box4: float | None = None
    tax_exempt_interest_box8: float | None = None


class Form1099NEC(BaseDoc):
    nonemployee_compensation_box1: float | None = None
    federal_tax_withheld_box4: float | None = None


class Form1099MISC(BaseDoc):
    rents_box1: float | None = None
    other_income_box3: float | None = None
    federal_tax_withheld_box4: float | None = None


class Form1098(BaseDoc):
    property_address: str | None = None
    mortgage_interest_box1: float | None = None
    outstanding_principal_box2: float | None = None
    mortgage_origination_date_box3: str | None = None
    points_paid_box6: float | None = None
    property_taxes_paid: float | None = None
    escrow_balance: float | None = None


class Form1098E(BaseDoc):
    student_loan_interest_box1: float | None = None


class Form5498SA(BaseDoc):
    employee_contributions_box2: float | None = None
    total_contributions_box3: float | None = None
    fair_market_value_box5: float | None = None


class Form1099SA(BaseDoc):
    gross_distribution_box1: float | None = None
    earnings_on_excess_box2: float | None = None
    distribution_code_box3: str | None = None


class Form1095A(BaseDoc):
    marketplace_policy_number: str | None = None
    annual_premium: float | None = None
    annual_slcsp_premium: float | None = None
    annual_advance_ptc: float | None = None


class ScheduleK1(BaseDoc):
    entity_ein: str | None = None
    ordinary_business_income: float | None = None
    rental_real_estate_income: float | None = None
    interest_income: float | None = None
    dividend_income: float | None = None


class PropertyTaxStatement(BaseDoc):
    property_address: str | None = None
    parcel_number: str | None = None
    total_tax_paid: float | None = None
    payment_date: str | None = None


class HOAStatement(BaseDoc):
    property_address: str | None = None
    total_paid: float | None = None
    period_start: str | None = None
    period_end: str | None = None


class InsuranceStatement(BaseDoc):
    property_address: str | None = None
    policy_number: str | None = None
    total_premium_paid: float | None = None
    coverage_period: str | None = None


class GenericDocument(BaseDoc):
    summary: str | None = Field(None, description="One-sentence description of the document")
    total_amount: float | None = None


SCHEMA_FOR_DOC_TYPE: dict[str, type[BaseDoc]] = {
    "W-2": W2,
    "1099-B": Form1099B,
    "1099-DIV": Form1099DIV,
    "1099-INT": Form1099INT,
    "1099-NEC": Form1099NEC,
    "1099-MISC": Form1099MISC,
    "1098": Form1098,
    "1098-E": Form1098E,
    "5498-SA": Form5498SA,
    "1099-SA": Form1099SA,
    "1095-A": Form1095A,
    "K-1": ScheduleK1,
    "property_tax_statement": PropertyTaxStatement,
    "hoa_statement": HOAStatement,
    "insurance_statement": InsuranceStatement,
    "unknown": GenericDocument,
}


def schema_for(doc_type: str) -> type[BaseDoc]:
    return SCHEMA_FOR_DOC_TYPE.get(doc_type, GenericDocument)


DocStatus = Literal["received", "extracted", "verified", "error"]
