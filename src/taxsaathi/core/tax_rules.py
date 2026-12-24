"""Statutory Indian income tax rules for AY 2026-27 (FY 2025-26) and AY 2025-26 (FY 2024-25)."""

from __future__ import annotations

from dataclasses import dataclass

from taxsaathi.core.models import AssessmentYear


@dataclass(frozen=True)
class TaxSlab:
    lower_bound: int
    upper_bound: int | None  # None means infinity
    rate: float


@dataclass(frozen=True)
class AssessmentYearRules:
    assessment_year: AssessmentYear
    basic_exemption_limit: int
    rebate_87a_threshold: int
    rebate_87a_max: int
    cess_rate: float
    slabs: tuple[TaxSlab, ...]
    sec_44ad_digital_rate: float = 0.06
    sec_44ad_cash_rate: float = 0.08
    sec_44ad_max_turnover_cash_over_5pct: int = 2_00_00_000  # ₹2 crore
    sec_44ad_max_turnover_digital_95pct: int = 3_00_00_000  # ₹3 crore
    itr4_max_total_income: int = 50_00_000  # ₹50 lakh
    itr4_max_agricultural_income: int = 5_000
    itr4_max_house_properties: int = 2
    prior_year_refund_condonation_years: int = 5  # CBDT Circular 11/2024 u/s 119(2)(b)


# Verified Finance Act 2025 — New Tax Regime (default u/s 115BAC) for FY 2025-26 / AY 2026-27
RULES_AY_2026_27 = AssessmentYearRules(
    assessment_year=AssessmentYear.AY_2026_27,
    basic_exemption_limit=4_00_000,
    rebate_87a_threshold=12_00_000,
    rebate_87a_max=60_000,
    cess_rate=0.04,
    slabs=(
        TaxSlab(0, 4_00_000, 0.00),
        TaxSlab(4_00_000, 8_00_000, 0.05),
        TaxSlab(8_00_000, 12_00_000, 0.10),
        TaxSlab(12_00_000, 16_00_000, 0.15),
        TaxSlab(16_00_000, 20_00_000, 0.20),
        TaxSlab(20_00_000, 24_00_000, 0.25),
        TaxSlab(24_00_000, None, 0.30),
    ),
)

# Finance Act 2024 — New Tax Regime for FY 2024-25 / AY 2025-26 (for prior-year support)
RULES_AY_2025_26 = AssessmentYearRules(
    assessment_year=AssessmentYear.AY_2025_26,
    basic_exemption_limit=3_00_000,
    rebate_87a_threshold=7_00_000,
    rebate_87a_max=25_000,
    cess_rate=0.04,
    slabs=(
        TaxSlab(0, 3_00_000, 0.00),
        TaxSlab(3_00_000, 7_00_000, 0.05),
        TaxSlab(7_00_000, 10_00_000, 0.10),
        TaxSlab(10_00_000, 12_00_000, 0.15),
        TaxSlab(12_00_000, 15_00_000, 0.20),
        TaxSlab(15_00_000, None, 0.30),
    ),
)

RULES_BY_AY: dict[AssessmentYear, AssessmentYearRules] = {
    AssessmentYear.AY_2026_27: RULES_AY_2026_27,
    AssessmentYear.AY_2025_26: RULES_AY_2025_26,
}


def get_rules(assessment_year: AssessmentYear) -> AssessmentYearRules:
    return RULES_BY_AY[assessment_year]
