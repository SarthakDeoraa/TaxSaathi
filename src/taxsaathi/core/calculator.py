"""Pure deterministic Section 44AD and New Tax Regime income tax calculator."""

from __future__ import annotations

import math

from taxsaathi.core.models import TaxComputationInput, TaxComputationResult
from taxsaathi.core.tax_rules import AssessmentYearRules, get_rules


class TaxCalculator:
    """Deterministic tax engine with zero LLM involvement."""

    @staticmethod
    def _compute_slab_tax(taxable_income: int, rules: AssessmentYearRules) -> int:
        if taxable_income <= 0:
            return 0
        tax = 0.0
        for slab in rules.slabs:
            if taxable_income <= slab.lower_bound:
                break
            upper = slab.upper_bound if slab.upper_bound is not None else taxable_income
            taxable_in_slab = min(taxable_income, upper) - slab.lower_bound
            if taxable_in_slab > 0:
                tax += taxable_in_slab * slab.rate
        return round(tax)

    @classmethod
    def calculate(cls, data: TaxComputationInput) -> TaxComputationResult:
        rules = get_rules(data.assessment_year)

        # Statutory minimum Section 44AD presumptive profit (rounded up to nearest rupee)
        profit_digital = math.ceil(data.digital_gross_receipts * rules.sec_44ad_digital_rate)
        profit_cash = math.ceil(data.cash_gross_receipts * rules.sec_44ad_cash_rate)
        min_presumptive_profit = profit_digital + profit_cash

        if data.declared_profit_override is not None:
            if data.declared_profit_override < min_presumptive_profit:
                raise ValueError(
                    f"Declared profit (₹{data.declared_profit_override:,}) cannot be less than "
                    f"Section 44AD minimum presumptive profit (₹{min_presumptive_profit:,}). "
                    "Declaring lower profit requires ITR-3 and audit/books of account."
                )
            declared_business_profit = data.declared_profit_override
        else:
            declared_business_profit = min_presumptive_profit

        total_gross_receipts = data.digital_gross_receipts + data.cash_gross_receipts
        gross_total_income = declared_business_profit + data.other_income
        # Under Sec 288A, total income is rounded to nearest multiple of ₹10
        total_taxable_income = int(round(gross_total_income / 10.0) * 10)

        slab_tax = cls._compute_slab_tax(total_taxable_income, rules)

        rebate_87a = 0
        marginal_relief = 0
        if data.is_resident:
            if total_taxable_income <= rules.rebate_87a_threshold:
                rebate_87a = min(slab_tax, rules.rebate_87a_max)
            else:
                # Marginal relief u/s 87A proviso: tax before cess cannot exceed income above threshold
                excess_income = total_taxable_income - rules.rebate_87a_threshold
                if slab_tax > excess_income:
                    marginal_relief = slab_tax - excess_income

        tax_after_rebate = max(0, slab_tax - rebate_87a - marginal_relief)
        cess = round(tax_after_rebate * rules.cess_rate) if tax_after_rebate > 0 else 0
        total_tax_liability = tax_after_rebate + cess

        if data.total_tds_deducted >= total_tax_liability:
            refund_due = data.total_tds_deducted - total_tax_liability
            tax_payable = 0
        else:
            refund_due = 0
            tax_payable = total_tax_liability - data.total_tds_deducted

        return TaxComputationResult(
            assessment_year=data.assessment_year,
            digital_gross_receipts=data.digital_gross_receipts,
            cash_gross_receipts=data.cash_gross_receipts,
            total_gross_receipts=total_gross_receipts,
            presumptive_profit_digital_6pct=profit_digital,
            presumptive_profit_cash_8pct=profit_cash,
            declared_business_profit=declared_business_profit,
            other_income=data.other_income,
            gross_total_income=gross_total_income,
            total_taxable_income=total_taxable_income,
            basic_exemption_limit=rules.basic_exemption_limit,
            rebate_87a_threshold=rules.rebate_87a_threshold,
            slab_tax_before_rebate=slab_tax,
            rebate_87a=rebate_87a,
            marginal_relief=marginal_relief,
            tax_after_rebate=tax_after_rebate,
            health_education_cess=cess,
            total_tax_liability=total_tax_liability,
            total_tds_deducted=data.total_tds_deducted,
            tax_payable=tax_payable,
            refund_due=refund_due,
        )
