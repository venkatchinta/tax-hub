"""Schedule E expense buckets.

The canonical list lives in the database (see migration 002) so reports can join
on line numbers. This module mirrors it for validation and prompt construction.
"""
from __future__ import annotations

from dataclasses import dataclass

# Confidence thresholds from the milestone spec.
AUTO_APPLY = 0.85       # at or above: applied, needs_review cleared
NEEDS_REVIEW = 0.50     # below this: forced to unclear_needs_review


@dataclass(frozen=True)
class Category:
    code: str
    line: int | None
    label: str
    prompt_hint: str
    counts_toward_schedule_e: bool = True


CATEGORIES: list[Category] = [
    Category("advertising", 5, "Advertising",
             "listing fees (Zillow, Apartments.com), marketing, signs"),
    Category("auto_travel", 6, "Auto and travel",
             "mileage, gas specifically for property visits, rental car or airfare to manage the property"),
    Category("cleaning_maintenance", 7, "Cleaning and maintenance",
             "house cleaners, lawn mowing, pool service, pest control, gutter cleaning, routine HVAC service"),
    Category("commissions", 8, "Commissions",
             "realtor commission, leasing agent fee"),
    Category("insurance", 9, "Insurance",
             "landlord policy, umbrella, flood, hazard — NOT personal auto or health"),
    Category("legal_professional", 10, "Legal and other professional fees",
             "attorney, CPA, tax prep specifically for the rental"),
    Category("management_fees", 11, "Management fees",
             "property manager monthly fee, tenant placement fee"),
    Category("mortgage_interest", 12, "Mortgage interest paid to banks",
             "only when explicitly labeled as mortgage interest; normally comes from the 1098"),
    Category("other_interest", 13, "Other interest",
             "loan interest that is not mortgage, e.g. a HELOC used for the rental"),
    Category("repairs", 14, "Repairs",
             "fixing broken things: plumbing repair, appliance repair, paint touch-up under $500, "
             "replacing a broken window pane"),
    Category("supplies", 15, "Supplies",
             "light bulbs, paint, small hardware, cleaning supplies kept at the property"),
    Category("taxes", 16, "Taxes",
             "property tax to the county, local business tax on the rental"),
    Category("utilities", 17, "Utilities",
             "water, gas, electric, trash, internet, sewer"),
    Category("depreciation", 18, "Depreciation",
             "read-only; computed outside this app"),
    Category("other", 19, "Other",
             "a deductible rental expense fitting no category above — requires a sub_label"),
    Category("capital_improvement", None, "Capital improvement",
             "adds value, extends life, or adapts the property: new roof, new HVAC system, "
             "kitchen remodel, appliances over $2500, flooring replacement, addition, new water heater",
             counts_toward_schedule_e=False),
    Category("personal_not_deductible", None, "Personal / not deductible",
             "clearly personal: groceries, personal auto gas, personal dining, transfers to "
             "personal accounts, ATM withdrawals",
             counts_toward_schedule_e=False),
    Category("unclear_needs_review", None, "Needs review",
             "cannot be confidently classified",
             counts_toward_schedule_e=False),
]

BY_CODE = {c.code: c for c in CATEGORIES}
CODES = [c.code for c in CATEGORIES]

# Never assigned automatically — these are user-only or externally computed.
NOT_AUTO_ASSIGNABLE = {"depreciation"}

CRITICAL_DISTINCTIONS = """Critical distinctions:
- REPAIR vs CAPITAL IMPROVEMENT: a repair restores original condition (fix a leak).
  A capital improvement betters, restores, or adapts (replace the entire roof, new
  kitchen). When in doubt and the amount is over $1000, prefer capital_improvement.
- UTILITIES vs MAINTENANCE: electric, water, and gas are utilities. An HVAC service
  call is cleaning_maintenance. A new HVAC unit is capital_improvement."""


def is_valid(code: str) -> bool:
    return code in BY_CODE


def counts_toward_schedule_e(code: str) -> bool:
    category = BY_CODE.get(code)
    return bool(category and category.counts_toward_schedule_e)


def label(code: str) -> str:
    category = BY_CODE.get(code)
    return category.label if category else code


def prompt_block() -> str:
    """The category list as the classifier prompt sees it."""
    lines = [
        f"- {c.code}: {c.prompt_hint}"
        for c in CATEGORIES
        if c.code not in NOT_AUTO_ASSIGNABLE
    ]
    return "\n".join(lines)
