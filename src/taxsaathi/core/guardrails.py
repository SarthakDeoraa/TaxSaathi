"""Deterministic ITR-4 eligibility guardrails and ITR-4 vs ITR-3 break-even evaluator."""

from __future__ import annotations

from taxsaathi.core.calculator import TaxCalculator
from taxsaathi.core.models import (
    AssessmentYear,
    GuardrailResult,
    TaxComputationInput,
    TaxpayerProfileFlags,
)
from taxsaathi.core.tax_rules import get_rules


class GuardrailEvaluator:
    """Enforces statutory ITR-4 boundaries and escalates complex/ITR-3 cases to CA review."""

    @classmethod
    def evaluate(
        cls,
        digital_gross_receipts: int,
        cash_gross_receipts: int,
        total_tds_deducted: int,
        flags: TaxpayerProfileFlags,
        assessment_year: AssessmentYear = AssessmentYear.AY_2026_27,
    ) -> GuardrailResult:
        rules = get_rules(assessment_year)
        reasons: list[str] = []
        advisories: list[str] = []

        total_turnover = digital_gross_receipts + cash_gross_receipts
        cash_ratio = (cash_gross_receipts / total_turnover) if total_turnover > 0 else 0.0

        # 1. Explicitly reject ITR-1 for gig workers
        if flags.requested_form == "ITR-1":
            advisories.append(
                "ITR-1 (Sahaj) cannot be used for gig-worker payouts. Platform delivery/driving earnings are "
                "business income under Section 44AD and must be filed using ITR-4 (Sugam), never ITR-1."
            )

        # 2. Statutory ITR-4 disqualification checks
        if not flags.is_resident:
            reasons.append("Non-Resident (NRI) / RNOR taxpayers are not eligible to file ITR-4.")

        if flags.has_foreign_assets_or_income:
            reasons.append("Taxpayers with foreign assets or foreign income cannot file ITR-4 (requires ITR-3).")

        if flags.is_company_director_or_unlisted_equity:
            reasons.append("Company directors or holders of unlisted equity shares cannot file ITR-4.")

        if flags.has_capital_gains_stcg_or_ltcg_above_125k:
            reasons.append(
                "Short-Term Capital Gains or Long-Term Capital Gains above ₹1.25 lakh are not eligible for ITR-4."
            )

        if flags.house_property_count > rules.itr4_max_house_properties:
            reasons.append(
                f"Income from more than {rules.itr4_max_house_properties} house properties requires ITR-3."
            )

        if flags.agricultural_income > rules.itr4_max_agricultural_income:
            reasons.append(
                f"Agricultural income exceeding ₹{rules.itr4_max_agricultural_income:,} cannot be reported in ITR-4."
            )

        # 3. Section 44AD turnover ceiling (₹3 Cr if cash <= 5%, else ₹2 Cr)
        max_turnover = (
            rules.sec_44ad_max_turnover_digital_95pct
            if cash_ratio <= 0.05
            else rules.sec_44ad_max_turnover_cash_over_5pct
        )
        if total_turnover > max_turnover:
            reasons.append(
                f"Annual gross receipts (₹{total_turnover:,}) exceed the Section 44AD presumptive limit "
                f"of ₹{max_turnover:,} (cash share: {cash_ratio * 100:.1f}%)."
            )

        # 4. Run presumptive calculation to verify ₹50 lakh total income limit & break-even check
        calc = TaxCalculator.calculate(
            TaxComputationInput(
                assessment_year=assessment_year,
                digital_gross_receipts=digital_gross_receipts,
                cash_gross_receipts=cash_gross_receipts,
                other_income=flags.other_sources_income + flags.salary_income,
                total_tds_deducted=total_tds_deducted,
                is_resident=flags.is_resident,
            )
        )

        if calc.total_taxable_income > rules.itr4_max_total_income:
            reasons.append(
                f"Total income (₹{calc.total_taxable_income:,}) exceeds the ₹50,00,000 maximum limit for ITR-4."
            )

        # 5. ITR-4 vs. ITR-3 Break-Even Check for actual expenses (petrol, bike servicing, insurance, gear, loan interest)
        if flags.wants_actual_expense_deductions or flags.requested_form == "ITR-3":
            if calc.total_tax_liability == 0:
                advisories.append(
                    f"Break-Even Check: Under Section 44AD (6% digital / 8% cash), your declared profit is "
                    f"₹{calc.declared_business_profit:,} and your tax payable is already ₹0 (full ₹{calc.refund_due:,} TDS refund). "
                    "Switching to ITR-3 to claim petrol/servicing/insurance bills adds bookkeeping work with zero extra tax savings. "
                    "ITR-4 is strongly recommended."
                )
            else:
                reasons.append(
                    f"Under Section 44AD presumptive taxation, you have a non-zero tax liability of "
                    f"₹{calc.total_tax_liability:,}. Claiming actual expenses (petrol, servicing, insurance, loan interest) "
                    "requires maintaining books of account and filing ITR-3 — escalating for CA review."
                )

        if reasons:
            return GuardrailResult(
                eligible_for_itr4=False,
                recommended_form="ITR-3" if flags.wants_actual_expense_deductions else "CA_REVIEW",
                escalate_to_ca=True,
                reasons=reasons,
                advisories=advisories,
            )

        return GuardrailResult(
            eligible_for_itr4=True,
            recommended_form="ITR-4",
            escalate_to_ca=False,
            reasons=[],
            advisories=advisories,
        )
