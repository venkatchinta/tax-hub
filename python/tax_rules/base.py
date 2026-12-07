"""Pluggable country tax rule interface, inputs, and registry."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterable


@dataclass
class ForecastInputs:
    """Normalized YTD / annual inputs fed into a CountryTaxRule."""

    tax_year: int
    filing_status: str
    tax_regime: str | None = None
    months_elapsed: int = 12
    annualize: bool = True

    wages: float = 0.0
    expected_annual_bonus: float = 0.0
    pre_tax_retirement: float = 0.0
    hsa_contributions: float = 0.0
    st_gain_loss: float = 0.0
    lt_gain_loss: float = 0.0
    ordinary_dividends: float = 0.0
    qualified_dividends: float = 0.0
    interest_income: float = 0.0
    rental_net_income: float = 0.0
    other_income: float = 0.0
    capital_loss_carryforward: float = 0.0

    federal_withheld: float = 0.0
    state_withheld: float = 0.0
    estimated_federal_paid: float = 0.0
    estimated_state_paid: float = 0.0
    foreign_tax_paid: float = 0.0
    state_tax_rate_pct: float = 0.0

    prior_year_total_tax: float | None = None
    prior_year_agi: float | None = None

    india_deductions_80c: float = 0.0
    india_deductions_80d: float = 0.0
    india_hra_exemption: float = 0.0


def progressive_tax(
    taxable: float,
    brackets: Iterable[tuple[float | None, float]],
) -> tuple[float, float]:
    """Compute progressive bracket tax and marginal rate from cumulative ceilings."""
    amount = max(0.0, float(taxable))
    bracket_list = list(brackets)
    if not bracket_list:
        return 0.0, 0.0

    prev = 0.0
    tax = 0.0
    marginal = float(bracket_list[0][1])

    for upper, rate in bracket_list:
        if amount <= prev:
            break
        ceiling = amount if upper is None else min(amount, float(upper))
        slice_amt = max(0.0, ceiling - prev)
        if slice_amt > 0.0:
            tax += slice_amt * float(rate)
            marginal = float(rate)
        if upper is None:
            break
        prev = float(upper)

    return round(tax, 2), marginal


def stacked_preferential_tax(
    ordinary_taxable: float,
    preferential_taxable: float,
    brackets: Iterable[tuple[float | None, float]],
) -> float:
    """Compute tax on preferential income stacked atop ordinary taxable income."""
    start = max(0.0, float(ordinary_taxable))
    pref = max(0.0, float(preferential_taxable))
    if pref <= 0.0:
        return 0.0

    end = start + pref
    prev = 0.0
    tax = 0.0
    for upper, rate in brackets:
        hi = end if upper is None else float(upper)
        band_low = max(prev, start)
        band_high = min(end, hi)
        if band_high > band_low:
            tax += (band_high - band_low) * float(rate)
        if upper is None or hi >= end:
            break
        prev = hi

    return round(tax, 2)


class CountryTaxRule(ABC):
    """Abstract base class for deterministic country tax rules."""

    code: str = ""
    name: str = ""
    currency_code: str = "USD"
    currency_symbol: str = "$"
    fiscal_year_start_month: int = 1

    @abstractmethod
    def fiscal_year_label(self, tax_year: int) -> str:
        """Human-readable fiscal year label (e.g. '2026' or 'FY 2025-26 (AY 2026-27)')."""

    @abstractmethod
    def fiscal_months(self, tax_year: int) -> list[str]:
        """Ordered list of 12 YYYY-MM month strings belonging to the fiscal year."""

    @abstractmethod
    def filing_statuses(self) -> list[dict]:
        """Supported filing status options: [{'code': ..., 'label': ...}]."""

    @abstractmethod
    def tax_regimes(self) -> list[dict]:
        """Supported tax regimes: [{'code': ..., 'label': ...}]."""

    @abstractmethod
    def quarterly_deadlines(self, tax_year: int) -> list[dict]:
        """Quarterly installment deadlines for the fiscal year."""

    @abstractmethod
    def supported_doc_types(self) -> list[str]:
        """Document types commonly used for this jurisdiction."""

    @abstractmethod
    def compute_forecast(self, inputs: ForecastInputs) -> dict:
        """Compute deterministic full-year tax estimate and next-year forecast."""

    def metadata(self, tax_year: int | None = None) -> dict:
        year = tax_year or 2026
        return {
            "code": self.code,
            "name": self.name,
            "currency_code": self.currency_code,
            "currency_symbol": self.currency_symbol,
            "fiscal_year_start_month": self.fiscal_year_start_month,
            "fiscal_year_label": self.fiscal_year_label(year),
            "fiscal_months": self.fiscal_months(year),
            "filing_statuses": self.filing_statuses(),
            "tax_regimes": self.tax_regimes(),
            "quarterly_deadlines": self.quarterly_deadlines(year),
            "supported_doc_types": self.supported_doc_types(),
        }


_REGISTRY: dict[str, CountryTaxRule] = {}


def register_country(rule: CountryTaxRule) -> None:
    code = (rule.code or "").strip().upper()
    if not code:
        raise ValueError("CountryTaxRule.code cannot be empty")
    _REGISTRY[code] = rule


def get_country(code: str) -> CountryTaxRule:
    normalized = (code or "US").strip().upper()
    if normalized not in _REGISTRY:
        supported = ", ".join(sorted(_REGISTRY))
        raise ValueError(f"Unsupported country '{code}'. Registered countries: {supported}")
    return _REGISTRY[normalized]


def list_countries(tax_year: int | None = None) -> list[dict]:
    return [rule.metadata(tax_year) for _, rule in sorted(_REGISTRY.items())]
