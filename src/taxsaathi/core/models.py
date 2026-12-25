"""Strict Pydantic v2 domain models for deterministic tax calculation and ITR-4 generation."""

from __future__ import annotations

import re
from datetime import date
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, field_validator

PAN_REGEX = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
CBDT_TAN_PREFIXES = (
    "HYD|VPN|BBN|BPL|JBP|CHE|CMB|MRI|DEL|CAL|MRT|AHM|BRD|RKT|SRT|BLR|AGR|KNP|"
    "CHN|TVD|ALD|LKN|MUM|NGP|AMR|JLD|PTL|RTK|KLP|NSK|PNE|PTN|RCH|JDH|JPR|SHL"
)
TAN_REGEX = re.compile(rf"^(?:{CBDT_TAN_PREFIXES})[A-Z][0-9]{{5}}[A-Z]$")
IFSC_REGEX = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
PIN_REGEX = re.compile(r"^[1-9][0-9]{5}$")
MIN_TAXPAYER_DOB = date(1925, 1, 1)
MAX_TAXPAYER_DOB = date(2008, 3, 31)


class AssessmentYear(StrEnum):
    AY_2026_27 = "2026-27"  # FY 2025-26 (Finance Act 2025)
    AY_2025_26 = "2025-26"  # FY 2024-25 (Prior-year support)

    @property
    def it_portal_code(self) -> str:
        """Four-digit AY start year used in ITD JSON schema (e.g., '2026')."""
        return self.value.split("-")[0]

    @property
    def financial_year_start(self) -> str:
        return str(int(self.it_portal_code) - 1)


class BusinessNatureCode(StrEnum):
    """Verified official ITD Nature of Business codes for gig workers."""

    COURIER_DELIVERY = "12001"  # Post and courier activities (Swiggy, Zomato, Blinkit, Zepto)
    PASSENGER_TRANSPORT = "11003"  # Passenger land transport (Uber, Ola, Rapido)
    OTHER_LOGISTICS = "11015"  # Other Transport & Logistics services n.e.c.

    @property
    def label(self) -> str:
        labels = {
            "12001": "Post and courier activities",
            "11003": "Passenger land transport",
            "11015": "Other Transport & Logistics services n.e.c.",
        }
        return labels[self.value]


class TDSSection(StrEnum):
    SEC_194C = "194C"
    SEC_194O = "194O"
    SEC_194J = "194J"
    SEC_194A = "194A"
    UNKNOWN = "UNKNOWN"


class TDSEntry(BaseModel):
    """Single TDS credit entry from Form 26AS Part A / AIS."""

    deductor_tan: str = Field(..., description="10-character TAN of platform/deductor")
    deductor_name: str = Field(..., min_length=2, max_length=125)
    section: TDSSection = TDSSection.SEC_194C
    gross_amount: int = Field(..., ge=0, description="Gross amount paid/credited in INR")
    tds_deducted: int = Field(..., ge=0, description="Total TDS deducted in INR")
    financial_year: str = Field(default="2025-26")

    @field_validator("deductor_tan")
    @classmethod
    def validate_tan(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not TAN_REGEX.match(cleaned):
            raise ValueError(f"Invalid TAN format: {value!r} (expected 4 letters + 5 digits + 1 letter)")
        return cleaned

    @property
    def effective_tds_rate(self) -> float:
        if self.gross_amount <= 0:
            return 0.0
        return round((self.tds_deducted / self.gross_amount) * 100.0, 2)


class AddressInfo(BaseModel):
    residence_no: str = Field(..., min_length=1, max_length=50)
    road_or_street: str = Field(default="", max_length=50)
    locality_or_area: str = Field(..., min_length=1, max_length=50)
    city_or_town: str = Field(..., min_length=1, max_length=50)
    state_code: str = Field(default="19", min_length=2, max_length=2, description="Official ITD 2-digit state code (e.g. 15=Karnataka, 19=Maharashtra)")
    pin_code: str = Field(..., description="6-digit Indian PIN code")
    country_code: str = Field(default="91")

    @field_validator("pin_code")
    @classmethod
    def validate_pin(cls, value: str) -> str:
        cleaned = value.strip()
        if not PIN_REGEX.match(cleaned):
            raise ValueError(f"Invalid Indian PIN code: {value!r}")
        return cleaned


class BankAccountInfo(BaseModel):
    ifsc_code: str = Field(..., description="11-character bank IFSC")
    bank_name: str = Field(..., min_length=2, max_length=125)
    account_number: str = Field(..., min_length=6, max_length=20)
    account_type: Literal["SB", "CA", "CC", "OD", "NRO", "OTH"] = "SB"
    is_prevalidated: bool = True

    @field_validator("ifsc_code")
    @classmethod
    def validate_ifsc(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not IFSC_REGEX.match(cleaned):
            raise ValueError(f"Invalid IFSC format: {value!r}")
        return cleaned

    @field_validator("account_number")
    @classmethod
    def validate_account_number(cls, value: str) -> str:
        cleaned = value.strip().replace(" ", "")
        if not cleaned.isalnum() or not (6 <= len(cleaned) <= 20) or set(cleaned) == {"0"}:
            raise ValueError("Bank account number must be 6-20 non-zero alphanumeric characters")
        return cleaned


class PersonalDetails(BaseModel):
    first_name: str = Field(..., min_length=1, max_length=25)
    middle_name: str = Field(default="", max_length=25)
    last_name: str = Field(..., min_length=1, max_length=75)
    father_name: str = Field(..., min_length=1, max_length=125)
    pan: str = Field(..., description="10-character PAN")
    dob: date = Field(..., description="Date of birth")
    mobile: str = Field(..., min_length=10, max_length=15)
    email: str = Field(default="rider@example.com")
    aadhaar_no: str | None = Field(default=None, pattern=r"^[0-9]{12}$")
    aadhaar_last4: str | None = Field(default=None, min_length=4, max_length=4)
    address: AddressInfo
    bank_account: BankAccountInfo
    verification_place: str = Field(default="Mumbai", min_length=2, max_length=50)

    @field_validator("pan")
    @classmethod
    def validate_pan(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not PAN_REGEX.match(cleaned):
            raise ValueError(f"Invalid PAN format: {value!r} (expected ABCDE1234F)")
        return cleaned

    @field_validator("dob")
    @classmethod
    def validate_dob(cls, value: date) -> date:
        if not (MIN_TAXPAYER_DOB <= value <= MAX_TAXPAYER_DOB):
            raise ValueError(
                f"Invalid DOB {value.isoformat()}: must be between {MIN_TAXPAYER_DOB.isoformat()} "
                f"and {MAX_TAXPAYER_DOB.isoformat()}"
            )
        return value

    @property
    def full_name(self) -> str:
        parts = [self.first_name, self.middle_name, self.last_name]
        return " ".join(p.strip() for p in parts if p and p.strip())

    @property
    def masked_pan(self) -> str:
        return f"{self.pan[:2]}XXXXX{self.pan[-3:]}"


class TaxpayerProfileFlags(BaseModel):
    """Eligibility and complexity flags evaluated by GuardrailEvaluator."""

    is_resident: bool = True
    has_foreign_assets_or_income: bool = False
    is_company_director_or_unlisted_equity: bool = False
    has_capital_gains_stcg_or_ltcg_above_125k: bool = False
    house_property_count: int = Field(default=0, ge=0)
    agricultural_income: int = Field(default=0, ge=0)
    other_sources_income: int = Field(default=0, ge=0)
    salary_income: int = Field(default=0, ge=0)
    wants_actual_expense_deductions: bool = False
    claimed_actual_expenses: int = Field(default=0, ge=0)
    requested_form: Literal["ITR-4", "ITR-1", "ITR-3"] = "ITR-4"


class TaxComputationInput(BaseModel):
    assessment_year: AssessmentYear = AssessmentYear.AY_2026_27
    digital_gross_receipts: int = Field(..., ge=0)
    cash_gross_receipts: int = Field(default=0, ge=0)
    declared_profit_override: int | None = Field(default=None, ge=0)
    other_income: int = Field(default=0, ge=0)
    total_tds_deducted: int = Field(default=0, ge=0)
    is_resident: bool = True


class TaxComputationResult(BaseModel):
    assessment_year: AssessmentYear
    digital_gross_receipts: int
    cash_gross_receipts: int
    total_gross_receipts: int
    presumptive_profit_digital_6pct: int
    presumptive_profit_cash_8pct: int
    declared_business_profit: int
    other_income: int
    gross_total_income: int
    total_taxable_income: int
    basic_exemption_limit: int
    rebate_87a_threshold: int
    slab_tax_before_rebate: int
    rebate_87a: int
    marginal_relief: int
    tax_after_rebate: int
    health_education_cess: int
    total_tax_liability: int
    total_tds_deducted: int
    tax_payable: int
    refund_due: int


class TDSDiagnosticResult(BaseModel):
    total_gross_from_tds: int
    total_tds_deducted: int
    has_206aa_no_pan_deduction: bool
    affected_deductors: list[str] = Field(default_factory=list)
    detected_sections: list[str] = Field(default_factory=list)
    alerts: list[str] = Field(default_factory=list)
    prior_year_recovery_note: str | None = None


class ReconciliationResult(BaseModel):
    app_reported_total: int
    ais_26as_total: int
    difference: int
    difference_pct: float
    is_reconciled: bool
    likely_reporting_lag: bool
    escalate_to_ca: bool
    notes: list[str] = Field(default_factory=list)


class GuardrailResult(BaseModel):
    eligible_for_itr4: bool
    recommended_form: Literal["ITR-4", "ITR-3", "CA_REVIEW"]
    escalate_to_ca: bool
    reasons: list[str] = Field(default_factory=list)
    advisories: list[str] = Field(default_factory=list)


class ITR4FilingInput(BaseModel):
    assessment_year: AssessmentYear = AssessmentYear.AY_2026_27
    personal: PersonalDetails
    business_name: str = Field(default="App-Based Delivery Services", min_length=2, max_length=125)
    business_code: BusinessNatureCode = BusinessNatureCode.COURIER_DELIVERY
    business_description: str = Field(default="Gig economy platform delivery partner services", max_length=150)
    digital_gross_receipts: int = Field(..., ge=0)
    cash_gross_receipts: int = Field(default=0, ge=0)
    other_income: int = Field(default=0, ge=0)
    tds_entries: list[TDSEntry] = Field(default_factory=list)
    declared_profit_override: int | None = Field(default=None, ge=0)
