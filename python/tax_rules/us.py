"""United States Federal + optional State effective rate deterministic tax rules."""
from __future__ import annotations

from tax_rules.base import (
    CountryTaxRule,
    ForecastInputs,
    progressive_tax,
    stacked_preferential_tax,
)

US_FILING_STATUSES = [
    {"code": "married_filing_jointly", "label": "Married filing jointly"},
    {"code": "single", "label": "Single"},
    {"code": "married_filing_separately", "label": "Married filing separately"},
    {"code": "head_of_household", "label": "Head of household"},
    {"code": "qualifying_surviving_spouse", "label": "Qualifying surviving spouse"},
]

US_STANDARD_DEDUCTION: dict[int, dict[str, float]] = {
    2025: {
        "single": 15000.0,
        "married_filing_jointly": 30000.0,
        "married_filing_separately": 15000.0,
        "head_of_household": 22500.0,
        "qualifying_surviving_spouse": 30000.0,
    },
    2026: {
        "single": 16100.0,
        "married_filing_jointly": 32200.0,
        "married_filing_separately": 16100.0,
        "head_of_household": 24150.0,
        "qualifying_surviving_spouse": 32200.0,
    },
}

US_ORDINARY_BRACKETS: dict[int, dict[str, list[tuple[float | None, float]]]] = {
    2025: {
        "single": [
            (11925.0, 0.10),
            (48475.0, 0.12),
            (103350.0, 0.22),
            (197300.0, 0.24),
            (250525.0, 0.32),
            (626350.0, 0.35),
            (None, 0.37),
        ],
        "married_filing_jointly": [
            (23850.0, 0.10),
            (96950.0, 0.12),
            (206700.0, 0.22),
            (394600.0, 0.24),
            (501050.0, 0.32),
            (751600.0, 0.35),
            (None, 0.37),
        ],
        "married_filing_separately": [
            (11925.0, 0.10),
            (48475.0, 0.12),
            (103350.0, 0.22),
            (197300.0, 0.24),
            (250525.0, 0.32),
            (375800.0, 0.35),
            (None, 0.37),
        ],
        "head_of_household": [
            (17000.0, 0.10),
            (64850.0, 0.12),
            (103350.0, 0.22),
            (197300.0, 0.24),
            (250500.0, 0.32),
            (626350.0, 0.35),
            (None, 0.37),
        ],
    },
    2026: {
        "single": [
            (12400.0, 0.10),
            (50400.0, 0.12),
            (105700.0, 0.22),
            (201775.0, 0.24),
            (256225.0, 0.32),
            (640600.0, 0.35),
            (None, 0.37),
        ],
        "married_filing_jointly": [
            (24800.0, 0.10),
            (100800.0, 0.12),
            (211400.0, 0.22),
            (403550.0, 0.24),
            (512450.0, 0.32),
            (768700.0, 0.35),
            (None, 0.37),
        ],
        "married_filing_separately": [
            (12400.0, 0.10),
            (50400.0, 0.12),
            (105700.0, 0.22),
            (201775.0, 0.24),
            (256225.0, 0.32),
            (384350.0, 0.35),
            (None, 0.37),
        ],
        "head_of_household": [
            (17700.0, 0.10),
            (67450.0, 0.12),
            (105700.0, 0.22),
            (201775.0, 0.24),
            (256200.0, 0.32),
            (640600.0, 0.35),
            (None, 0.37),
        ],
    },
}

US_LTCG_BRACKETS: dict[int, dict[str, list[tuple[float | None, float]]]] = {
    2025: {
        "single": [(48350.0, 0.00), (533400.0, 0.15), (None, 0.20)],
        "married_filing_jointly": [(96700.0, 0.00), (600050.0, 0.15), (None, 0.20)],
        "married_filing_separately": [(48350.0, 0.00), (300000.0, 0.15), (None, 0.20)],
        "head_of_household": [(64750.0, 0.00), (566700.0, 0.15), (None, 0.20)],
    },
    2026: {
        "single": [(49450.0, 0.00), (545500.0, 0.15), (None, 0.20)],
        "married_filing_jointly": [(98900.0, 0.00), (613700.0, 0.15), (None, 0.20)],
        "married_filing_separately": [(49450.0, 0.00), (306850.0, 0.15), (None, 0.20)],
        "head_of_household": [(66200.0, 0.00), (579600.0, 0.15), (None, 0.20)],
    },
}

US_CONTRIBUTION_LIMITS: dict[int, dict[str, float]] = {
    2025: {"limit_401k": 23500.0, "limit_hsa_self": 4300.0, "limit_hsa_family": 8550.0},
    2026: {"limit_401k": 24500.0, "limit_hsa_self": 4400.0, "limit_hsa_family": 8750.0},
}

US_SURTAX_THRESHOLDS: dict[str, float] = {
    "single": 200000.0,
    "married_filing_jointly": 250000.0,
    "qualifying_surviving_spouse": 250000.0,
    "married_filing_separately": 125000.0,
    "head_of_household": 200000.0,
}


def _resolve_year_table(tax_year: int) -> tuple[int, str | None]:
    if tax_year in US_STANDARD_DEDUCTION:
        return tax_year, None
    if tax_year > max(US_STANDARD_DEDUCTION):
        ref = max(US_STANDARD_DEDUCTION)
        return ref, f"Using {ref} IRS inflation tables as baseline estimate for tax year {tax_year}."
    ref = min(US_STANDARD_DEDUCTION)
    return ref, f"Using {ref} IRS inflation tables as baseline estimate for tax year {tax_year}."


class USTaxRule(CountryTaxRule):
    code = "US"
    name = "United States"
    currency_code = "USD"
    currency_symbol = "$"
    fiscal_year_start_month = 1

    def fiscal_year_label(self, tax_year: int) -> str:
        return f"{tax_year}"

    def fiscal_months(self, tax_year: int) -> list[str]:
        return [f"{tax_year}-{m:02d}" for m in range(1, 13)]

    def filing_statuses(self) -> list[dict]:
        return list(US_FILING_STATUSES)

    def tax_regimes(self) -> list[dict]:
        return [{"code": "standard", "label": "Standard Deduction (Federal + optional State %)"}]

    def quarterly_deadlines(self, tax_year: int) -> list[dict]:
        return [
            {"quarter": "Q1", "due_date": f"{tax_year}-04-15", "label": "Q1 (Jan 1 – Mar 31)", "cumulative_pct": 25.0},
            {"quarter": "Q2", "due_date": f"{tax_year}-06-15", "label": "Q2 (Apr 1 – May 31)", "cumulative_pct": 50.0},
            {"quarter": "Q3", "due_date": f"{tax_year}-09-15", "label": "Q3 (Jun 1 – Aug 31)", "cumulative_pct": 75.0},
            {"quarter": "Q4", "due_date": f"{tax_year + 1}-01-15", "label": "Q4 (Sep 1 – Dec 31)", "cumulative_pct": 100.0},
        ]

    def supported_doc_types(self) -> list[str]:
        return [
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
            "K-1",
            "1098",
            "5498-SA",
            "tax_return_federal",
            "tax_return_state",
        ]

    def _evaluate_year(self, inputs: ForecastInputs, target_year: int) -> dict:
        assumptions: list[str] = []
        ref_year, year_note = _resolve_year_table(target_year)
        if year_note:
            assumptions.append(year_note)

        valid_codes = {s["code"] for s in US_FILING_STATUSES}
        status = inputs.filing_status if inputs.filing_status in valid_codes else "single"
        if status != inputs.filing_status:
            assumptions.append(f"Filing status '{inputs.filing_status}' defaulted to 'single' for US calculations.")

        lookup_status = "married_filing_jointly" if status == "qualifying_surviving_spouse" else status
        months = max(1, min(12, int(inputs.months_elapsed)))
        scale = (12.0 / months) if inputs.annualize else 1.0

        # Recurring items annualize; realized gains, expected bonus, and estimated cash payments stay unscaled.
        proj_wages = round(inputs.wages * scale, 2)
        proj_bonus = round(max(0.0, inputs.expected_annual_bonus), 2)
        proj_pretax_ret = round(max(0.0, inputs.pre_tax_retirement) * scale, 2)
        proj_hsa = round(max(0.0, inputs.hsa_contributions) * scale, 2)
        proj_ord_div = round(inputs.ordinary_dividends * scale, 2)
        proj_qual_div = round(min(max(0.0, inputs.qualified_dividends * scale), max(0.0, proj_ord_div)), 2)
        proj_interest = round(inputs.interest_income * scale, 2)
        proj_rental = round(inputs.rental_net_income * scale, 2)
        proj_other = round(inputs.other_income * scale, 2)

        proj_fed_withheld = round(inputs.federal_withheld * scale, 2)
        proj_state_withheld = round(inputs.state_withheld * scale, 2)

        # Schedule D capital gain/loss netting + prior carryforward
        st = float(inputs.st_gain_loss)
        lt = float(inputs.lt_gain_loss)
        cf_prior = max(0.0, float(inputs.capital_loss_carryforward))
        net_cg = round(st + lt - cf_prior, 2)

        cap_loss_limit = 1500.0 if status == "married_filing_separately" else 3000.0
        if net_cg >= 0.0:
            allowed_cg = net_cg
            carryforward_next = 0.0
        else:
            allowed_cg = -min(abs(net_cg), cap_loss_limit)
            carryforward_next = round(max(0.0, abs(net_cg) - cap_loss_limit), 2)

        adj_st = st - cf_prior
        if adj_st < 0.0 and lt > 0.0:
            lt_preferential = max(0.0, lt + adj_st)
        elif adj_st >= 0.0 and lt < 0.0:
            lt_preferential = 0.0
        else:
            lt_preferential = max(0.0, lt)
        if net_cg <= 0.0:
            lt_preferential = 0.0
        preferential = round(lt_preferential + proj_qual_div, 2)

        gross_income = round(
            proj_wages
            + proj_bonus
            + proj_ord_div
            + proj_interest
            + proj_rental
            + proj_other
            + max(0.0, net_cg),
            2,
        )
        agi = round(
            max(
                0.0,
                proj_wages
                + proj_bonus
                - proj_pretax_ret
                - proj_hsa
                + proj_ord_div
                + proj_interest
                + proj_rental
                + proj_other
                + allowed_cg,
            ),
            2,
        )

        std_ded = US_STANDARD_DEDUCTION[ref_year][status]
        taxable_income = round(max(0.0, agi - std_ded), 2)

        pref_taxable = min(preferential, taxable_income)
        ordinary_taxable = round(max(0.0, taxable_income - pref_taxable), 2)

        ordinary_tax, marginal_rate = progressive_tax(ordinary_taxable, US_ORDINARY_BRACKETS[ref_year][lookup_status])
        pref_tax = stacked_preferential_tax(
            ordinary_taxable,
            pref_taxable,
            US_LTCG_BRACKETS[ref_year][lookup_status],
        )

        surtax_thresh = US_SURTAX_THRESHOLDS[status]
        addl_medicare = round(0.009 * max(0.0, (proj_wages + proj_bonus) - surtax_thresh), 2)
        net_inv_income = max(0.0, proj_ord_div + proj_interest + max(0.0, net_cg) + max(0.0, proj_rental))
        niit = round(0.038 * min(net_inv_income, max(0.0, agi - surtax_thresh)), 2)

        ftc = round(min(max(0.0, inputs.foreign_tax_paid), ordinary_tax + pref_tax), 2)
        projected_federal_tax = round(max(0.0, ordinary_tax + pref_tax + addl_medicare + niit - ftc), 2)
        projected_state_tax = round(max(0.0, agi) * max(0.0, float(inputs.state_tax_rate_pct)) / 100.0, 2)
        projected_total_tax = round(projected_federal_tax + projected_state_tax, 2)

        est_fed = round(max(0.0, inputs.estimated_federal_paid), 2)
        est_state = round(max(0.0, inputs.estimated_state_paid), 2)

        ytd_payments_actual = round(inputs.federal_withheld + inputs.state_withheld + est_fed + est_state, 2)
        projected_total_payments = round(proj_fed_withheld + proj_state_withheld + est_fed + est_state, 2)
        projected_balance_due = round(projected_total_tax - projected_total_payments, 2)
        projected_refund = round(max(0.0, -projected_balance_due), 2)

        federal_balance_due = round(projected_federal_tax - (proj_fed_withheld + est_fed), 2)
        state_balance_due = round(projected_state_tax - (proj_state_withheld + est_state), 2)

        effective_rate = round((projected_total_tax / agi * 100.0) if agi > 0 else 0.0, 2)

        # IRS Safe Harbor (Federal): lesser of 90% current year or 100%/110% of prior year total tax
        ninety_pct = round(projected_federal_tax * 0.90, 2)
        prior_safe = None
        prior_pct_used = None
        if inputs.prior_year_total_tax is not None:
            high_earner_thresh = 75000.0 if status == "married_filing_separately" else 150000.0
            prior_pct_used = 110 if (inputs.prior_year_agi or 0.0) > high_earner_thresh else 100
            prior_safe = round(max(0.0, float(inputs.prior_year_total_tax)) * (prior_pct_used / 100.0), 2)
            safe_harbor_target = min(ninety_pct, prior_safe)
        else:
            safe_harbor_target = ninety_pct

        safe_harbor_paid = round(proj_fed_withheld + est_fed, 2)
        safe_harbor_remaining = round(max(0.0, safe_harbor_target - safe_harbor_paid), 2)
        safe_harbor_met = safe_harbor_remaining <= 0.01

        # Quarterly 1040-ES installment schedule
        quarterly_schedule = []
        annual_est_needed = round(max(0.0, safe_harbor_target - proj_fed_withheld), 2)
        for q in self.quarterly_deadlines(target_year):
            target_cum = round(annual_est_needed * (q["cumulative_pct"] / 100.0), 2)
            quarterly_schedule.append({
                "quarter": q["quarter"],
                "due_date": q["due_date"],
                "label": q["label"],
                "cumulative_pct": q["cumulative_pct"],
                "cumulative_target": target_cum,
                "remaining_to_target": round(max(0.0, target_cum - est_fed), 2),
            })

        limits = US_CONTRIBUTION_LIMITS[ref_year]
        hsa_limit = limits["limit_hsa_family"] if status == "married_filing_jointly" else limits["limit_hsa_self"]
        headroom = {
            "limit_401k": limits["limit_401k"],
            "projected_401k": proj_pretax_ret,
            "remaining_401k": round(max(0.0, limits["limit_401k"] - proj_pretax_ret), 2),
            "limit_hsa": hsa_limit,
            "projected_hsa": proj_hsa,
            "remaining_hsa": round(max(0.0, hsa_limit - proj_hsa), 2),
        }

        if inputs.annualize and months < 12:
            assumptions.append(
                f"Recurring income, pre-tax deferrals, and paycheck withholding annualized from {months}/12 months; "
                "realized capital gains and estimated payments are counted at actuals."
            )
        if inputs.state_tax_rate_pct > 0:
            assumptions.append(f"State income tax modeled at effective rate of {inputs.state_tax_rate_pct:.2f}% on AGI.")

        return {
            "country_code": self.code,
            "country_name": self.name,
            "currency_code": self.currency_code,
            "currency_symbol": self.currency_symbol,
            "tax_year": target_year,
            "fiscal_year_label": self.fiscal_year_label(target_year),
            "filing_status": status,
            "tax_regime": "standard",
            "annualized": inputs.annualize,
            "months_elapsed": months,
            "income_summary": {
                "wages_and_bonus": round(proj_wages + proj_bonus, 2),
                "pre_tax_retirement": proj_pretax_ret,
                "hsa_contributions": proj_hsa,
                "ordinary_dividends": proj_ord_div,
                "qualified_dividends": proj_qual_div,
                "interest_income": proj_interest,
                "rental_net_income": proj_rental,
                "other_income": proj_other,
                "st_gain_loss": round(st, 2),
                "lt_gain_loss": round(lt, 2),
                "capital_loss_carryforward_applied": round(cf_prior, 2),
                "net_capital_gain_loss": net_cg,
                "allowed_capital_gain_loss": round(allowed_cg, 2),
                "capital_loss_carryforward_next": carryforward_next,
                "gross_income": gross_income,
                "agi": agi,
                "standard_deduction": std_ded,
                "taxable_income": taxable_income,
            },
            "tax_breakdown": {
                "ordinary_income_tax": ordinary_tax,
                "preferential_cg_div_tax": pref_tax,
                "additional_medicare_tax": addl_medicare,
                "niit": niit,
                "foreign_tax_credit": ftc,
                "projected_federal_tax": projected_federal_tax,
                "projected_state_tax": projected_state_tax,
                "state_tax_rate_pct": round(max(0.0, float(inputs.state_tax_rate_pct)), 2),
                "federal_balance_due": federal_balance_due,
                "state_balance_due": state_balance_due,
            },
            "payments_summary": {
                "ytd_federal_withheld": round(inputs.federal_withheld, 2),
                "ytd_state_withheld": round(inputs.state_withheld, 2),
                "projected_federal_withheld": proj_fed_withheld,
                "projected_state_withheld": proj_state_withheld,
                "estimated_federal_paid": est_fed,
                "estimated_state_paid": est_state,
                "ytd_payments_actual": ytd_payments_actual,
            },
            "projected_total_tax": projected_total_tax,
            "projected_total_payments": projected_total_payments,
            "projected_balance_due": projected_balance_due,
            "projected_refund": projected_refund,
            "effective_tax_rate_pct": effective_rate,
            "marginal_tax_rate_pct": round(marginal_rate * 100.0, 2),
            "safe_harbor": {
                "ninety_pct_current": ninety_pct,
                "prior_year_total_tax": inputs.prior_year_total_tax,
                "prior_year_pct_applied": prior_pct_used,
                "prior_year_safe_harbor": prior_safe,
                "target": safe_harbor_target,
                "covered_by_withholding_and_estimated": safe_harbor_paid,
                "remaining": safe_harbor_remaining,
                "met": safe_harbor_met,
            },
            "quarterly_schedule": quarterly_schedule,
            "headroom": headroom,
            "assumptions": assumptions,
        }

    def compute_forecast(self, inputs: ForecastInputs) -> dict:
        current = self._evaluate_year(inputs, inputs.tax_year)

        # Next-year run-rate projection carries current recurring wages/withholding/investments forward into year + 1
        next_inputs = ForecastInputs(
            tax_year=inputs.tax_year + 1,
            filing_status=inputs.filing_status,
            tax_regime=inputs.tax_regime,
            months_elapsed=12,
            annualize=False,
            wages=current["income_summary"]["wages_and_bonus"],
            expected_annual_bonus=0.0,
            pre_tax_retirement=current["income_summary"]["pre_tax_retirement"],
            hsa_contributions=current["income_summary"]["hsa_contributions"],
            st_gain_loss=inputs.st_gain_loss,
            lt_gain_loss=inputs.lt_gain_loss,
            ordinary_dividends=current["income_summary"]["ordinary_dividends"],
            qualified_dividends=current["income_summary"]["qualified_dividends"],
            interest_income=current["income_summary"]["interest_income"],
            rental_net_income=current["income_summary"]["rental_net_income"],
            other_income=current["income_summary"]["other_income"],
            capital_loss_carryforward=current["income_summary"]["capital_loss_carryforward_next"],
            federal_withheld=current["payments_summary"]["projected_federal_withheld"],
            state_withheld=current["payments_summary"]["projected_state_withheld"],
            estimated_federal_paid=0.0,
            estimated_state_paid=0.0,
            foreign_tax_paid=inputs.foreign_tax_paid,
            state_tax_rate_pct=inputs.state_tax_rate_pct,
            prior_year_total_tax=current["tax_breakdown"]["projected_federal_tax"],
            prior_year_agi=current["income_summary"]["agi"],
        )
        nxt = self._evaluate_year(next_inputs, inputs.tax_year + 1)
        current["next_year_forecast"] = {
            "tax_year": inputs.tax_year + 1,
            "fiscal_year_label": nxt["fiscal_year_label"],
            "projected_federal_tax": nxt["tax_breakdown"]["projected_federal_tax"],
            "projected_state_tax": nxt["tax_breakdown"]["projected_state_tax"],
            "projected_total_tax": nxt["projected_total_tax"],
            "safe_harbor_target": nxt["safe_harbor"]["target"],
            "suggested_quarterly_estimated": round(
                max(0.0, nxt["safe_harbor"]["target"] - nxt["payments_summary"]["projected_federal_withheld"]) / 4.0,
                2,
            ),
        }
        return current
