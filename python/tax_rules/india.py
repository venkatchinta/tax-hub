"""India Income Tax deterministic rules — New Regime (Sec. 115BAC) & Old Regime + Advance Tax."""
from __future__ import annotations

from tax_rules.base import CountryTaxRule, ForecastInputs, progressive_tax

INDIA_FILING_STATUSES = [
    {"code": "individual_below_60", "label": "Individual (below 60 yrs)"},
    {"code": "senior_citizen_60_80", "label": "Senior citizen (60 – 80 yrs)"},
    {"code": "super_senior_80_plus", "label": "Super senior (80+ yrs)"},
    {"code": "huf", "label": "Hindu Undivided Family (HUF)"},
]

INDIA_REGIMES = [
    {"code": "new", "label": "New Tax Regime (Sec. 115BAC)"},
    {"code": "old", "label": "Old Tax Regime (80C / 80D / HRA)"},
]


def _surcharge_rate(total_taxable: float, special_cg_only: bool = False) -> float:
    if total_taxable > 20_000_000:
        return 0.15 if special_cg_only else 0.25
    if total_taxable > 10_000_000:
        return 0.15
    if total_taxable > 5_000_000:
        return 0.10
    return 0.0


def _calc_india_regime(
    *,
    regime: str,
    tax_year: int,
    status: str,
    salary: float,
    other_ordinary: float,
    stcg: float,
    ltcg: float,
    ded_80c: float,
    ded_80d: float,
    hra: float,
) -> dict:
    regime = "old" if (regime or "").strip().lower() == "old" else "new"
    salary = max(0.0, salary)
    other_ordinary = max(0.0, other_ordinary)
    stcg_pos = max(0.0, stcg)
    ltcg_pos = max(0.0, ltcg)

    if regime == "new":
        std_ded = min(salary, 75_000.0 if tax_year >= 2024 else 50_000.0)
        chapter_via = 0.0
        hra_used = 0.0
        normal_taxable = max(0.0, (salary - std_ded) + other_ordinary)

        if tax_year >= 2025:
            slabs = [
                (400_000.0, 0.00),
                (800_000.0, 0.05),
                (1_200_000.0, 0.10),
                (1_600_000.0, 0.15),
                (2_000_000.0, 0.20),
                (2_400_000.0, 0.25),
                (None, 0.30),
            ]
            rebate_limit = 1_200_000.0
        else:
            slabs = [
                (300_000.0, 0.00),
                (700_000.0, 0.05),
                (1_000_000.0, 0.10),
                (1_200_000.0, 0.15),
                (1_500_000.0, 0.20),
                (None, 0.30),
            ]
            rebate_limit = 700_000.0

        slab_tax, marginal_rate = progressive_tax(normal_taxable, slabs)
        # Sec. 87A rebate applies to normal income; marginal relief caps normal tax at income above threshold
        if normal_taxable <= rebate_limit:
            rebate = slab_tax
        else:
            excess = normal_taxable - rebate_limit
            rebate = max(0.0, slab_tax - excess) if slab_tax > excess else 0.0
        normal_tax_after_rebate = round(max(0.0, slab_tax - rebate), 2)
    else:
        std_ded = min(salary, 50_000.0)
        ded_80c_used = min(max(0.0, ded_80c), 150_000.0)
        ded_80d_cap = 100_000.0 if status in ("senior_citizen_60_80", "super_senior_80_plus") else 50_000.0
        ded_80d_used = min(max(0.0, ded_80d), ded_80d_cap)
        hra_used = max(0.0, hra)
        chapter_via = round(ded_80c_used + ded_80d_used, 2)
        normal_taxable = max(0.0, (salary - std_ded - hra_used) + other_ordinary - chapter_via)

        if status == "super_senior_80_plus":
            slabs = [(500_000.0, 0.00), (1_000_000.0, 0.20), (None, 0.30)]
        elif status == "senior_citizen_60_80":
            slabs = [(300_000.0, 0.00), (500_000.0, 0.05), (1_000_000.0, 0.20), (None, 0.30)]
        else:
            slabs = [(250_000.0, 0.00), (500_000.0, 0.05), (1_000_000.0, 0.20), (None, 0.30)]

        slab_tax, marginal_rate = progressive_tax(normal_taxable, slabs)
        rebate = min(slab_tax, 12_500.0) if normal_taxable <= 500_000.0 else 0.0
        normal_tax_after_rebate = round(max(0.0, slab_tax - rebate), 2)

    # Equity / listed securities capital gains (Sec. 111A & Sec. 112A)
    stcg_tax = round(stcg_pos * 0.20, 2)
    ltcg_tax = round(max(0.0, ltcg_pos - 125_000.0) * 0.125, 2)
    cg_tax = round(stcg_tax + ltcg_tax, 2)

    total_taxable = round(normal_taxable + stcg_pos + ltcg_pos, 2)
    normal_surcharge = round(normal_tax_after_rebate * _surcharge_rate(total_taxable, False), 2)
    cg_surcharge = round(cg_tax * _surcharge_rate(total_taxable, True), 2)
    surcharge = round(normal_surcharge + cg_surcharge, 2)

    cess = round((normal_tax_after_rebate + cg_tax + surcharge) * 0.04, 2)
    total_tax = round(normal_tax_after_rebate + cg_tax + surcharge + cess, 2)

    return {
        "regime": regime,
        "standard_deduction": round(std_ded, 2),
        "hra_exemption": round(hra_used, 2),
        "chapter_via_deductions": chapter_via,
        "normal_taxable_income": round(normal_taxable, 2),
        "total_taxable_income": total_taxable,
        "slab_tax_before_rebate": round(slab_tax, 2),
        "rebate_87a": round(rebate, 2),
        "slab_tax": normal_tax_after_rebate,
        "stcg_tax_111a": stcg_tax,
        "ltcg_tax_112a": ltcg_tax,
        "capital_gains_tax": cg_tax,
        "surcharge": surcharge,
        "health_education_cess": cess,
        "total_tax": total_tax,
        "marginal_rate_pct": round(marginal_rate * 100.0, 2),
    }


class IndiaTaxRule(CountryTaxRule):
    code = "IN"
    name = "India"
    currency_code = "INR"
    currency_symbol = "₹"
    fiscal_year_start_month = 4

    def fiscal_year_label(self, tax_year: int) -> str:
        return f"FY {tax_year}-{str(tax_year + 1)[-2:]} (AY {tax_year + 1}-{str(tax_year + 2)[-2:]})"

    def fiscal_months(self, tax_year: int) -> list[str]:
        return [f"{tax_year}-{m:02d}" for m in range(4, 13)] + [
            f"{tax_year + 1}-{m:02d}" for m in range(1, 4)
        ]

    def filing_statuses(self) -> list[dict]:
        return list(INDIA_FILING_STATUSES)

    def tax_regimes(self) -> list[dict]:
        return list(INDIA_REGIMES)

    def quarterly_deadlines(self, tax_year: int) -> list[dict]:
        return [
            {"quarter": "Q1", "due_date": f"{tax_year}-06-15", "label": "1st Installment (by Jun 15)", "cumulative_pct": 15.0},
            {"quarter": "Q2", "due_date": f"{tax_year}-09-15", "label": "2nd Installment (by Sep 15)", "cumulative_pct": 45.0},
            {"quarter": "Q3", "due_date": f"{tax_year}-12-15", "label": "3rd Installment (by Dec 15)", "cumulative_pct": 75.0},
            {"quarter": "Q4", "due_date": f"{tax_year + 1}-03-15", "label": "4th Installment (by Mar 15)", "cumulative_pct": 100.0},
        ]

    def supported_doc_types(self) -> list[str]:
        return [
            "in_form16",
            "in_ais_26as",
            "in_capital_gains",
            "in_itr",
            "paystub",
            "monthly_brokerage_statement",
        ]

    def _evaluate_year(self, inputs: ForecastInputs, target_year: int) -> dict:
        assumptions: list[str] = []
        valid_codes = {s["code"] for s in INDIA_FILING_STATUSES}
        status = inputs.filing_status if inputs.filing_status in valid_codes else "individual_below_60"
        if status != inputs.filing_status:
            assumptions.append(
                f"Filing status '{inputs.filing_status}' defaulted to 'individual_below_60' for India slabs."
            )

        selected_regime = "old" if (inputs.tax_regime or "").strip().lower() == "old" else "new"
        months = max(1, min(12, int(inputs.months_elapsed)))
        scale = (12.0 / months) if inputs.annualize else 1.0

        proj_salary = round((inputs.wages * scale) + max(0.0, inputs.expected_annual_bonus), 2)
        proj_dividends = round(inputs.ordinary_dividends * scale, 2)
        proj_interest = round(inputs.interest_income * scale, 2)
        proj_rental = round(inputs.rental_net_income * scale, 2)
        proj_other = round(inputs.other_income * scale, 2)
        other_ordinary = round(proj_dividends + proj_interest + proj_rental + proj_other, 2)

        stcg = float(inputs.st_gain_loss)
        ltcg = float(inputs.lt_gain_loss)
        gross_income = round(proj_salary + other_ordinary + max(0.0, stcg) + max(0.0, ltcg), 2)

        new_calc = _calc_india_regime(
            regime="new",
            tax_year=target_year,
            status=status,
            salary=proj_salary,
            other_ordinary=other_ordinary,
            stcg=stcg,
            ltcg=ltcg,
            ded_80c=inputs.india_deductions_80c,
            ded_80d=inputs.india_deductions_80d,
            hra=inputs.india_hra_exemption,
        )
        old_calc = _calc_india_regime(
            regime="old",
            tax_year=target_year,
            status=status,
            salary=proj_salary,
            other_ordinary=other_ordinary,
            stcg=stcg,
            ltcg=ltcg,
            ded_80c=inputs.india_deductions_80c,
            ded_80d=inputs.india_deductions_80d,
            hra=inputs.india_hra_exemption,
        )
        active = new_calc if selected_regime == "new" else old_calc

        recommended = "new" if new_calc["total_tax"] <= old_calc["total_tax"] else "old"
        savings = round(abs(new_calc["total_tax"] - old_calc["total_tax"]), 2)

        proj_tds = round((inputs.federal_withheld + inputs.state_withheld) * scale, 2)
        adv_paid = round(max(0.0, inputs.estimated_federal_paid + inputs.estimated_state_paid), 2)

        ytd_payments_actual = round(inputs.federal_withheld + inputs.state_withheld + adv_paid, 2)
        projected_total_payments = round(proj_tds + adv_paid, 2)
        projected_total_tax = active["total_tax"]
        projected_balance_due = round(projected_total_tax - projected_total_payments, 2)
        projected_refund = round(max(0.0, -projected_balance_due), 2)
        effective_rate = round((projected_total_tax / gross_income * 100.0) if gross_income > 0 else 0.0, 2)

        net_advance_liability = round(max(0.0, projected_total_tax - proj_tds), 2)
        advance_tax_required = net_advance_liability >= 10_000.0
        quarterly_schedule = []
        for q in self.quarterly_deadlines(target_year):
            target_cum = round(net_advance_liability * (q["cumulative_pct"] / 100.0), 2) if advance_tax_required else 0.0
            quarterly_schedule.append({
                "quarter": q["quarter"],
                "due_date": q["due_date"],
                "label": q["label"],
                "cumulative_pct": q["cumulative_pct"],
                "cumulative_target": target_cum,
                "remaining_to_target": round(max(0.0, target_cum - adv_paid), 2),
            })

        if inputs.annualize and months < 12:
            assumptions.append(
                f"Recurring salary, dividends, and TDS annualized from {months}/12 months; "
                "capital gains (STCG 111A / LTCG 112A) and Advance Tax paid are counted at actuals."
            )
        assumptions.append("Equity STCG modeled at 20% (Sec. 111A) and LTCG at 12.5% above ₹1,25,000 exemption (Sec. 112A), plus 4% Health & Education Cess.")

        return {
            "country_code": self.code,
            "country_name": self.name,
            "currency_code": self.currency_code,
            "currency_symbol": self.currency_symbol,
            "tax_year": target_year,
            "fiscal_year_label": self.fiscal_year_label(target_year),
            "filing_status": status,
            "tax_regime": selected_regime,
            "annualized": inputs.annualize,
            "months_elapsed": months,
            "income_summary": {
                "wages_and_bonus": proj_salary,
                "pre_tax_retirement": 0.0,
                "hsa_contributions": 0.0,
                "ordinary_dividends": proj_dividends,
                "qualified_dividends": 0.0,
                "interest_income": proj_interest,
                "rental_net_income": proj_rental,
                "other_income": proj_other,
                "st_gain_loss": round(stcg, 2),
                "lt_gain_loss": round(ltcg, 2),
                "capital_loss_carryforward_applied": 0.0,
                "net_capital_gain_loss": round(stcg + ltcg, 2),
                "allowed_capital_gain_loss": round(stcg + ltcg, 2),
                "capital_loss_carryforward_next": 0.0,
                "gross_income": gross_income,
                "agi": gross_income,
                "standard_deduction": active["standard_deduction"],
                "taxable_income": active["total_taxable_income"],
            },
            "tax_breakdown": {
                "slab_tax": active["slab_tax"],
                "rebate_87a": active["rebate_87a"],
                "stcg_tax_111a": active["stcg_tax_111a"],
                "ltcg_tax_112a": active["ltcg_tax_112a"],
                "capital_gains_tax": active["capital_gains_tax"],
                "surcharge": active["surcharge"],
                "health_education_cess": active["health_education_cess"],
            },
            "regime_comparison": {
                "selected": selected_regime,
                "recommended": recommended,
                "savings": savings,
                "new": new_calc,
                "old": old_calc,
            },
            "payments_summary": {
                "ytd_tds": round(inputs.federal_withheld + inputs.state_withheld, 2),
                "projected_tds": proj_tds,
                "advance_tax_paid": adv_paid,
                "ytd_payments_actual": ytd_payments_actual,
            },
            "projected_total_tax": projected_total_tax,
            "projected_total_payments": projected_total_payments,
            "projected_balance_due": projected_balance_due,
            "projected_refund": projected_refund,
            "effective_tax_rate_pct": effective_rate,
            "marginal_tax_rate_pct": active["marginal_rate_pct"],
            "safe_harbor": {
                "advance_tax_required": advance_tax_required,
                "threshold": 10_000.0,
                "target": net_advance_liability if advance_tax_required else 0.0,
                "covered_by_withholding_and_estimated": round(proj_tds + adv_paid, 2),
                "remaining": round(max(0.0, net_advance_liability - adv_paid), 2) if advance_tax_required else 0.0,
                "met": (not advance_tax_required) or adv_paid >= net_advance_liability - 0.01,
            },
            "quarterly_schedule": quarterly_schedule,
            "headroom": {},
            "assumptions": assumptions,
        }

    def compute_forecast(self, inputs: ForecastInputs) -> dict:
        current = self._evaluate_year(inputs, inputs.tax_year)

        next_inputs = ForecastInputs(
            tax_year=inputs.tax_year + 1,
            filing_status=inputs.filing_status,
            tax_regime=inputs.tax_regime,
            months_elapsed=12,
            annualize=False,
            wages=current["income_summary"]["wages_and_bonus"],
            expected_annual_bonus=0.0,
            st_gain_loss=inputs.st_gain_loss,
            lt_gain_loss=inputs.lt_gain_loss,
            ordinary_dividends=current["income_summary"]["ordinary_dividends"],
            interest_income=current["income_summary"]["interest_income"],
            rental_net_income=current["income_summary"]["rental_net_income"],
            other_income=current["income_summary"]["other_income"],
            federal_withheld=current["payments_summary"]["projected_tds"],
            state_withheld=0.0,
            india_deductions_80c=inputs.india_deductions_80c,
            india_deductions_80d=inputs.india_deductions_80d,
            india_hra_exemption=inputs.india_hra_exemption,
        )
        nxt = self._evaluate_year(next_inputs, inputs.tax_year + 1)
        current["next_year_forecast"] = {
            "tax_year": inputs.tax_year + 1,
            "fiscal_year_label": nxt["fiscal_year_label"],
            "projected_total_tax": nxt["projected_total_tax"],
            "advance_tax_target": nxt["safe_harbor"]["target"],
            "q1_advance_tax_15pct": round(nxt["safe_harbor"]["target"] * 0.15, 2),
        }
        return current
