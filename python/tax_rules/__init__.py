"""Multi-country tax rules package.

To add a new country (e.g. UK, CA, AU):
  1. Subclass CountryTaxRule in a new module (e.g. python/tax_rules/uk.py).
  2. Call register_country(YourCountryRule()) here.
"""
from __future__ import annotations

from tax_rules.base import (
    CountryTaxRule,
    ForecastInputs,
    get_country,
    list_countries,
    progressive_tax,
    register_country,
    stacked_preferential_tax,
)
from tax_rules.india import IndiaTaxRule
from tax_rules.us import USTaxRule

register_country(USTaxRule())
register_country(IndiaTaxRule())

__all__ = [
    "CountryTaxRule",
    "ForecastInputs",
    "USTaxRule",
    "IndiaTaxRule",
    "register_country",
    "get_country",
    "list_countries",
    "progressive_tax",
    "stacked_preferential_tax",
]
