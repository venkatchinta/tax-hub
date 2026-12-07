"""Pydantic schemas per document type. These drive structured extraction."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

DOC_TYPES = [
    "tax_return_federal",
    "tax_return_state",
    "irs_transcript",
    "W-2",
    "paystub",
    "monthly_brokerage_statement",
    "1099-B",
    "1099-DA",
    "1099-DIV",
    "1099-INT",
    "1099-NEC",
    "1099-MISC",
    "1099-R",
    "1098",
    "1098-E",
    "1095-A",
    "5498-SA",
    "1099-SA",
    "property_tax_statement",
    "hoa_statement",
    "insurance_statement",
    "charitable_receipt",
    "vehicle_purchase",
    "foreign_account_statement",
    "K-1",
    "in_form16",
    "in_ais_26as",
    "in_capital_gains",
    "in_itr",
    "unknown",
]

CATEGORY_FOR_DOC_TYPE = {
    "tax_return_federal": "returns",
    "tax_return_state": "returns",
    "irs_transcript": "returns",
    "W-2": "income",
    "paystub": "income",
    "monthly_brokerage_statement": "income",
    "1099-B": "income",
    "1099-DA": "income",
    "1099-DIV": "income",
    "1099-INT": "income",
    "1099-NEC": "income",
    "1099-MISC": "income",
    "1099-R": "income",
    "K-1": "income",
    "in_form16": "income",
    "in_ais_26as": "income",
    "in_capital_gains": "income",
    "in_itr": "returns",
    "1098": "primary_home",
    "property_tax_statement": "primary_home",
    "hoa_statement": "rental",
    "insurance_statement": "rental",
    "5498-SA": "hsa",
    "1099-SA": "hsa",
    "1098-E": "other",
    "1095-A": "other",
    "charitable_receipt": "other",
    "vehicle_purchase": "other",
    "foreign_account_statement": "other",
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
    box12_d_401k: float | None = Field(None, description="Box 12 Code D traditional 401(k) elective deferrals")
    box12_aa_roth_401k: float | None = Field(None, description="Box 12 Code AA designated Roth 401(k) contributions")
    box12_w_employer_hsa: float | None = Field(None, description="Box 12 Code W employer & cafeteria-plan HSA contributions")
    box12_c_group_term_life: float | None = Field(None, description="Box 12 Code C taxable group-term life insurance")
    box12_dd_health_coverage: float | None = Field(None, description="Box 12 Code DD employer-sponsored health coverage cost")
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


class Form1099DA(BaseDoc):
    account_number: str | None = None
    short_term_proceeds: float | None = None
    short_term_cost_basis: float | None = None
    long_term_proceeds: float | None = None
    long_term_cost_basis: float | None = None
    basis_reported_to_irs: bool | None = Field(
        None, description="Whether cost basis was reported to the IRS (Box G/J vs Box H/K)"
    )
    federal_tax_withheld_box4: float | None = None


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


class Form1099R(BaseDoc):
    gross_distribution_box1: float | None = None
    taxable_amount_box2a: float | None = None
    taxable_amount_not_determined_box2b: bool | None = None
    capital_gain_box3: float | None = None
    federal_tax_withheld_box4: float | None = None
    employee_contributions_box5: float | None = None
    distribution_codes_box7: str | None = Field(
        None, description="Box 7 distribution code(s), e.g. '7', 'G', 'J, P'"
    )
    is_ira_sep_simple: bool | None = None
    state_tax_withheld_box14: float | None = None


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
    ownership_percentage: float | None = Field(None, description="Ending profit/capital ownership percentage")
    ordinary_business_income: float | None = None
    rental_real_estate_income: float | None = None
    interest_income: float | None = None
    dividend_income: float | None = None
    self_employment_earnings_box14: float | None = None
    distributions_box19: float | None = None
    qbi_income_box20_z: float | None = Field(None, description="Section 199A QBI income or loss from Box 20 Code Z")
    beginning_capital_account: float | None = None
    ending_capital_account: float | None = None
    is_passive_activity: bool | None = None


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


class CharitableReceipt(BaseDoc):
    organization_name: str | None = None
    organization_ein: str | None = None
    donation_date: str | None = None
    donation_amount: float | None = None
    donation_type: str | None = Field(None, description="'cash' or 'noncash'")
    tax_deductible: bool | None = Field(None, description="Whether the receipt is from an eligible 501(c)(3) charity")
    goods_or_services_received: bool | None = None


class VehiclePurchase(BaseDoc):
    purchase_date: str | None = None
    vehicle_year: int | None = None
    make_model: str | None = None
    vin: str | None = None
    sale_price: float | None = None
    sales_tax_paid: float | None = None
    lienholder: str | None = None


class ForeignAccountStatement(BaseDoc):
    institution_name: str | None = None
    country: str | None = None
    account_type: str | None = Field(None, description="bank, brokerage, or other financial account")
    currency: str | None = None
    max_value_usd: float | None = Field(None, description="Maximum account value during the year in USD (for FBAR)")
    year_end_value_usd: float | None = None
    interest_earned_usd: float | None = None


class FederalTaxReturn(BaseDoc):
    filing_status: str | None = None
    adjusted_gross_income: float | None = Field(None, description="Form 1040 Line 11 Adjusted Gross Income (AGI)")
    taxable_income: float | None = Field(None, description="Form 1040 Line 15 Taxable income")
    total_tax: float | None = Field(None, description="Form 1040 Line 24 Total tax")
    total_payments: float | None = Field(None, description="Form 1040 Line 33 Total payments")
    refund_amount: float | None = Field(None, description="Form 1040 Line 35a Refund amount")
    amount_owed: float | None = Field(None, description="Form 1040 Line 37 Amount you owe")
    filed_date: str | None = None
    preparer_or_software: str | None = None


class StateTaxReturn(BaseDoc):
    state: str | None = Field(None, description="Two-letter US state code, e.g. CA, NY, TX")
    filing_status: str | None = None
    adjusted_gross_income: float | None = None
    total_tax: float | None = None
    refund_amount: float | None = None
    amount_owed: float | None = None
    filed_date: str | None = None


class IRSTranscript(BaseDoc):
    transcript_type: str | None = Field(None, description="Return Transcript, Account Transcript, or Wage & Income")
    adjusted_gross_income: float | None = None
    taxable_income: float | None = None
    total_tax: float | None = None
    account_balance: float | None = None


class Paystub(BaseDoc):
    statement_month: str | None = Field(None, description="Pay period month YYYY-MM")
    pay_date: str | None = None
    gross_pay_ytd: float | None = Field(None, description="Year-to-date gross / taxable wages")
    federal_tax_withheld_ytd: float | None = None
    state_tax_withheld_ytd: float | None = None
    pre_tax_retirement_ytd: float | None = None
    hsa_contributions_ytd: float | None = None


class MonthlyBrokerageStatement(BaseDoc):
    account_number: str | None = None
    statement_month: str | None = Field(None, description="Statement month YYYY-MM")
    short_term_gain_loss_ytd: float | None = None
    long_term_gain_loss_ytd: float | None = None
    ordinary_dividends_ytd: float | None = None
    qualified_dividends_ytd: float | None = None
    interest_income_ytd: float | None = None
    foreign_tax_paid_ytd: float | None = None
    federal_tax_withheld_ytd: float | None = None
    unrealized_gain_loss: float | None = None


class IndiaForm16(BaseDoc):
    employer_tan: str | None = None
    assessment_year: str | None = None
    gross_salary: float | None = None
    standard_deduction: float | None = None
    chapter_via_deductions: float | None = None
    net_taxable_income: float | None = None
    tds_deducted: float | None = None


class IndiaAIS26AS(BaseDoc):
    assessment_year: str | None = None
    salary_income: float | None = None
    interest_income: float | None = None
    dividend_income: float | None = None
    tds_total: float | None = None
    advance_tax_paid: float | None = None


class IndiaCapitalGainsStatement(BaseDoc):
    statement_month: str | None = Field(None, description="Optional YYYY-MM for mid-year P&L statements")
    short_term_gain_loss: float | None = None
    long_term_gain_loss: float | None = None
    dividend_income: float | None = None
    unrealized_gain_loss: float | None = None


class IndiaITR(BaseDoc):
    itr_form: str | None = Field(None, description="ITR-1, ITR-2, ITR-3, or ITR-4")
    assessment_year: str | None = None
    regime: str | None = Field(None, description="new or old")
    gross_total_income: float | None = None
    total_income: float | None = None
    total_tax_liability: float | None = None
    total_taxes_paid: float | None = None
    refund_amount: float | None = None
    tax_payable: float | None = None
    filed_date: str | None = None


class GenericDocument(BaseDoc):
    summary: str | None = Field(None, description="One-sentence description of the document")
    total_amount: float | None = None


SCHEMA_FOR_DOC_TYPE: dict[str, type[BaseDoc]] = {
    "tax_return_federal": FederalTaxReturn,
    "tax_return_state": StateTaxReturn,
    "irs_transcript": IRSTranscript,
    "W-2": W2,
    "paystub": Paystub,
    "monthly_brokerage_statement": MonthlyBrokerageStatement,
    "1099-B": Form1099B,
    "1099-DA": Form1099DA,
    "1099-DIV": Form1099DIV,
    "1099-INT": Form1099INT,
    "1099-NEC": Form1099NEC,
    "1099-MISC": Form1099MISC,
    "1099-R": Form1099R,
    "1098": Form1098,
    "1098-E": Form1098E,
    "5498-SA": Form5498SA,
    "1099-SA": Form1099SA,
    "1095-A": Form1095A,
    "K-1": ScheduleK1,
    "property_tax_statement": PropertyTaxStatement,
    "hoa_statement": HOAStatement,
    "insurance_statement": InsuranceStatement,
    "charitable_receipt": CharitableReceipt,
    "vehicle_purchase": VehiclePurchase,
    "foreign_account_statement": ForeignAccountStatement,
    "in_form16": IndiaForm16,
    "in_ais_26as": IndiaAIS26AS,
    "in_capital_gains": IndiaCapitalGainsStatement,
    "in_itr": IndiaITR,
    "unknown": GenericDocument,
}


def schema_for(doc_type: str) -> type[BaseDoc]:
    return SCHEMA_FOR_DOC_TYPE.get(doc_type, GenericDocument)


DocStatus = Literal["received", "extracted", "verified", "error"]
