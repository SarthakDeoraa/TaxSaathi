"""Pure deterministic Indian income tax domain engine (zero LLM dependencies)."""

from taxsaathi.core.calculator import TaxCalculator
from taxsaathi.core.guardrails import GuardrailEvaluator
from taxsaathi.core.itr4_builder import ITR4SchemaBuilder
from taxsaathi.core.models import (
    AddressInfo,
    AssessmentYear,
    BankAccountInfo,
    BusinessNatureCode,
    GuardrailResult,
    ITR4FilingInput,
    PersonalDetails,
    ReconciliationResult,
    TaxComputationResult,
    TDSDiagnosticResult,
    TDSEntry,
)
from taxsaathi.core.tds_classifier import TDSClassifier

__all__ = [
    "AddressInfo",
    "AssessmentYear",
    "BankAccountInfo",
    "BusinessNatureCode",
    "GuardrailEvaluator",
    "GuardrailResult",
    "ITR4FilingInput",
    "ITR4SchemaBuilder",
    "PersonalDetails",
    "ReconciliationResult",
    "TaxCalculator",
    "TaxComputationResult",
    "TDSClassifier",
    "TDSDiagnosticResult",
    "TDSEntry",
]
