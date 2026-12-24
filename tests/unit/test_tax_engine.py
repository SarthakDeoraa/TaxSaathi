"""Unit tests for the deterministic tax engine, canonical Test Vectors A & B, TDS diagnostics, and guardrails."""

import pytest

from taxsaathi.core.calculator import TaxCalculator
from taxsaathi.core.guardrails import GuardrailEvaluator
from taxsaathi.core.models import (
    AssessmentYear,
    TaxComputationInput,
    TaxpayerProfileFlags,
    TDSEntry,
    TDSSection,
)
from taxsaathi.core.tds_classifier import TDSClassifier


def test_vector_a_low_income_194c_rider() -> None:
    """Canonical Test Vector A (1% Section 194C): ₹15k/mo = ₹1,80,000/yr -> ₹10,800 profit, ₹0 tax, ₹1,800 refund."""
    res = TaxCalculator.calculate(
        TaxComputationInput(
            assessment_year=AssessmentYear.AY_2026_27,
            digital_gross_receipts=1_80_000,
            total_tds_deducted=1_800,
        )
    )
    assert res.declared_business_profit == 10_800
    assert res.total_tax_liability == 0
    assert res.tax_payable == 0
    assert res.refund_due == 1_800


def test_vector_a_206aa_no_pan_variant() -> None:
    """Canonical Test Vector A (20% Section 206AA): ₹1,80,000/yr, ₹36,000 TDS -> full ₹36,000 refund + missing-PAN alert."""
    calc = TaxCalculator.calculate(
        TaxComputationInput(
            assessment_year=AssessmentYear.AY_2026_27,
            digital_gross_receipts=1_80_000,
            total_tds_deducted=36_000,
        )
    )
    assert calc.declared_business_profit == 10_800
    assert calc.total_tax_liability == 0
    assert calc.refund_due == 36_000

    diag = TDSClassifier.diagnose(
        [
            TDSEntry(
                deductor_tan="BLRB12345C",
                deductor_name="Bundl Technologies Pvt Ltd (Swiggy)",
                section=TDSSection.SEC_194C,
                gross_amount=1_80_000,
                tds_deducted=36_000,
            )
        ]
    )
    assert diag.has_206aa_no_pan_deduction is True
    assert "Bundl Technologies Pvt Ltd (Swiggy)" in diag.affected_deductors
    assert diag.prior_year_recovery_note is not None
    assert "119(2)(b)" in diag.prior_year_recovery_note
    assert "5 years" in diag.prior_year_recovery_note


def test_vector_b_mid_tier_194c_rider() -> None:
    """Canonical Test Vector B: ₹4,00,000 digital payouts, ₹4,000 TDS -> ₹24,000 profit, ₹0 tax, ₹4,000 refund."""
    res = TaxCalculator.calculate(
        TaxComputationInput(
            assessment_year=AssessmentYear.AY_2026_27,
            digital_gross_receipts=4_00_000,
            total_tds_deducted=4_000,
        )
    )
    assert res.declared_business_profit == 24_000
    assert res.total_tax_liability == 0
    assert res.tax_payable == 0
    assert res.refund_due == 4_000


def test_ay_2026_27_new_regime_87a_rebate_and_marginal_relief() -> None:
    """Verify Finance Act 2025 AY 2026-27 rules: ₹4L exemption, ₹12L 87A rebate (₹0 tax), marginal relief just above ₹12L."""
    # Exactly ₹12,00,000 profit (6% of ₹2,00,00,000 digital receipts) -> ₹60,000 slab tax, ₹60,000 87A rebate -> ₹0 tax
    at_12l = TaxCalculator.calculate(
        TaxComputationInput(
            assessment_year=AssessmentYear.AY_2026_27,
            digital_gross_receipts=2_00_00_000,
            total_tds_deducted=2_00_000,
        )
    )
    assert at_12l.declared_business_profit == 12_00_000
    assert at_12l.slab_tax_before_rebate == 60_000
    assert at_12l.rebate_87a == 60_000
    assert at_12l.total_tax_liability == 0
    assert at_12l.refund_due == 2_00_000

    # ₹12,10,000 income -> slab tax = 60,000 + 1,500 = 61,500; marginal relief caps pre-cess tax to ₹10,000
    just_above_12l = TaxCalculator.calculate(
        TaxComputationInput(
            assessment_year=AssessmentYear.AY_2026_27,
            digital_gross_receipts=2_00_00_000,
            other_income=10_000,
            total_tds_deducted=0,
        )
    )
    assert just_above_12l.tax_after_rebate == 10_000
    assert just_above_12l.marginal_relief == 51_500
    assert just_above_12l.health_education_cess == 400
    assert just_above_12l.total_tax_liability == 10_400


def test_section_44ad_cash_and_digital_mix_and_override_guard() -> None:
    res = TaxCalculator.calculate(
        TaxComputationInput(
            digital_gross_receipts=1_00_000,
            cash_gross_receipts=50_000,
            total_tds_deducted=1_000,
        )
    )
    assert res.presumptive_profit_digital_6pct == 6_000
    assert res.presumptive_profit_cash_8pct == 4_000
    assert res.declared_business_profit == 10_000

    with pytest.raises(ValueError, match="cannot be less than Section 44AD minimum"):
        TaxCalculator.calculate(
            TaxComputationInput(
                digital_gross_receipts=1_00_000,
                declared_profit_override=4_000,
            )
        )


def test_194o_diagnostics_and_reconciliation_lag() -> None:
    diag = TDSClassifier.diagnose(
        [
            TDSEntry(
                deductor_tan="DELZ98765A",
                deductor_name="Zomato Limited",
                section=TDSSection.SEC_194O,
                gross_amount=6_00_000,
                tds_deducted=30_000,  # 5% no-PAN u/s 206AA
            )
        ]
    )
    assert diag.has_206aa_no_pan_deduction is True

    lag = TDSClassifier.reconcile_app_vs_ais(app_reported_total=4_00_000, ais_26as_total=3_50_000)
    assert lag.likely_reporting_lag is True
    assert lag.escalate_to_ca is False

    mismatch = TDSClassifier.reconcile_app_vs_ais(app_reported_total=2_00_000, ais_26as_total=4_50_000)
    assert mismatch.escalate_to_ca is True


def test_guardrails_itr4_vs_itr3_break_even_and_disqualifications() -> None:
    # Break-even: rider wants petrol deductions, but 6% profit already gives ₹0 tax -> keep ITR-4!
    be_ok = GuardrailEvaluator.evaluate(
        digital_gross_receipts=4_00_000,
        cash_gross_receipts=0,
        total_tds_deducted=4_000,
        flags=TaxpayerProfileFlags(wants_actual_expense_deductions=True, claimed_actual_expenses=1_20_000),
    )
    assert be_ok.eligible_for_itr4 is True
    assert be_ok.escalate_to_ca is False
    assert any("Break-Even Check" in adv for adv in be_ok.advisories)

    # Break-even escalation: high income where 6% presumptive yields tax > 0 and rider wants ITR-3 expenses
    be_esc = GuardrailEvaluator.evaluate(
        digital_gross_receipts=2_50_00_000,
        cash_gross_receipts=0,
        total_tds_deducted=2_50_000,
        flags=TaxpayerProfileFlags(wants_actual_expense_deductions=True),
    )
    assert be_esc.eligible_for_itr4 is False
    assert be_esc.escalate_to_ca is True
    assert be_esc.recommended_form == "ITR-3"

    # Turnover > ₹3 crore or foreign assets -> escalate
    over_limit = GuardrailEvaluator.evaluate(
        digital_gross_receipts=3_50_00_000,
        cash_gross_receipts=0,
        total_tds_deducted=3_50_000,
        flags=TaxpayerProfileFlags(has_foreign_assets_or_income=True),
    )
    assert over_limit.eligible_for_itr4 is False
    assert over_limit.escalate_to_ca is True
    assert len(over_limit.reasons) >= 2
