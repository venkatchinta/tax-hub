"""The tax profile: the user's answer to 'what documents do I expect this year?'"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

FilingStatus = Literal[
    "single",
    "married_filing_jointly",
    "married_filing_separately",
    "head_of_household",
    "qualifying_surviving_spouse",
    "individual_below_60",
    "senior_citizen_60_80",
    "super_senior_80_plus",
    "huf",
]


class Employer(BaseModel):
    name: str
    expects_w2: bool = True


class BrokerageAccount(BaseModel):
    institution: str
    expects_1099_b: bool = True
    expects_1099_div: bool = True
    expects_1099_int: bool = False
    expects_1099_da: bool = False


class RentalProperty(BaseModel):
    label: str = Field(..., description="Short name, e.g. 'Maple St'")
    address: str | None = None
    has_mortgage: bool = True
    mortgage_servicer: str | None = None
    has_hoa: bool = False
    is_foreign: bool = False
    country: str | None = None


class PrimaryHome(BaseModel):
    address: str | None = None
    has_mortgage: bool = True
    mortgage_servicer: str | None = None


class TaxProfile(BaseModel):
    filing_status: FilingStatus = "married_filing_jointly"
    employers: list[Employer] = Field(default_factory=list)
    brokerages: list[BrokerageAccount] = Field(default_factory=list)
    primary_home: PrimaryHome | None = None
    rentals: list[RentalProperty] = Field(default_factory=list)
    has_hsa: bool = False
    hsa_custodian: str | None = None
    has_crypto: bool = False
    crypto_exchanges: list[str] = Field(default_factory=list)
    has_student_loans: bool = False
    has_marketplace_insurance: bool = False
    has_k1: bool = False
    has_retirement_distributions: bool = False
    has_charitable_donations: bool = False
    purchased_vehicle: bool = False
    has_foreign_accounts: bool = False
    foreign_account_countries: list[str] = Field(default_factory=list)
    is_prior_year_archive: bool = False
    expect_federal_return: bool = False
    expect_state_return: bool = False
    state_code: str | None = None
    expect_irs_transcript: bool = False
    made_estimated_payments: bool = False
    country_code: str = "US"
    tax_regime: str | None = None
    state_tax_rate_pct: float = 0.0
    expected_annual_bonus: float = 0.0
    india_deductions_80c: float = 0.0
    india_deductions_80d: float = 0.0
    india_hra_exemption: float = 0.0
    notes: str | None = None
