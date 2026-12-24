"""Official CBDT AY 2026-27 ITR-4 (Sugam) JSON builder and Draft-04 schema validator."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import jsonschema

from taxsaathi.core.calculator import TaxCalculator
from taxsaathi.core.models import (
    ITR4FilingInput,
    TaxComputationInput,
    TaxComputationResult,
    TDSSection,
)

DEFAULT_SCHEMA_PATH = Path(__file__).resolve().parents[3] / "schemas" / "ITR-4_2026_Main_V1.1.json"

# Official CBDT ITR-4_2026_Main_V1.1.json TDSSection enum mapping
CBDT_TDS_SECTION_MAP: dict[TDSSection, str] = {
    TDSSection.SEC_194C: "94C",
    TDSSection.SEC_194O: "94O",
    TDSSection.SEC_194A: "94A",
    TDSSection.SEC_194J: "94J-A",
    TDSSection.UNKNOWN: "94C",
}


def _zero_chapter_via_block() -> dict[str, int]:
    """Official CBDT required Chapter VI-A deductions structure (all zero under New Tax Regime)."""
    return {
        "Section80C": 0,
        "Section80CCC": 0,
        "Section80CCDEmployeeOrSE": 0,
        "Section80CCD1B": 0,
        "Section80CCDEmployer": 0,
        "Section80D": 0,
        "Section80DD": 0,
        "Section80DDB": 0,
        "Section80E": 0,
        "Section80G": 0,
        "Section80GG": 0,
        "Section80GGC": 0,
        "Section80U": 0,
        "Section80TTA": 0,
        "Section80TTB": 0,
        "AnyOthSec80CCH": 0,
        "TotalChapVIADeductions": 0,
    }


class ITR4SchemaBuilder:
    """Constructs and validates ITR-4 JSON payloads directly against CBDT's official ITR-4_2026_Main_V1.1.json."""

    def __init__(self, schema_path: str | Path | None = None) -> None:
        self.schema_path = Path(schema_path) if schema_path else DEFAULT_SCHEMA_PATH
        self._schema: dict[str, Any] | None = None

    @property
    def schema(self) -> dict[str, Any]:
        if self._schema is None:
            with self.schema_path.open("r", encoding="utf-8") as fh:
                self._schema = json.load(fh)
        return self._schema

    def build(
        self,
        filing: ITR4FilingInput,
        creation_date: date | None = None,
    ) -> tuple[dict[str, Any], TaxComputationResult]:
        """Build and strictly validate an official CBDT AY 2026-27 ITR-4 JSON payload."""
        today = creation_date or date.today()
        total_tds = sum(entry.tds_deducted for entry in filing.tds_entries)

        calc = TaxCalculator.calculate(
            TaxComputationInput(
                assessment_year=filing.assessment_year,
                digital_gross_receipts=filing.digital_gross_receipts,
                cash_gross_receipts=filing.cash_gross_receipts,
                declared_profit_override=filing.declared_profit_override,
                other_income=filing.other_income,
                total_tds_deducted=total_tds,
                is_resident=True,
            )
        )

        p = filing.personal
        addr = p.address
        bank = p.bank_account

        # Normalize mobile to 10-digit integer (CBDT Address.MobileNo requires integer)
        mobile_digits = "".join(ch for ch in p.mobile if ch.isdigit())[-10:]
        mobile_int = int(mobile_digits) if mobile_digits and not mobile_digits.startswith("0") else 9999999999

        personal_info: dict[str, Any] = {
            "AssesseeName": {
                "FirstName": p.first_name.upper()[:25],
                "MiddleName": p.middle_name.upper()[:25],
                "SurNameOrOrgName": p.last_name.upper()[:75],
            },
            "PAN": p.pan,
            "Address": {
                "ResidenceNo": addr.residence_no[:50],
                "RoadOrStreet": addr.road_or_street[:50],
                "LocalityOrArea": addr.locality_or_area[:50],
                "CityOrTownOrDistrict": addr.city_or_town[:50],
                "StateCode": addr.state_code,
                "CountryCode": addr.country_code,
                "PinCode": int(addr.pin_code),
                "CountryCodeMobile": 91,
                "MobileNo": mobile_int,
                "EmailAddress": p.email[:125],
            },
            "SecondaryAdd": "N",
            "DOB": p.dob.isoformat(),
            "EmployerCategory": "NA",
            "Status": "I",
        }
        if p.aadhaar_no:
            personal_info["AadhaarCardNo"] = p.aadhaar_no

        itr4_body: dict[str, Any] = {
            "CreationInfo": {
                "SWVersionNo": "1.0",
                "SWCreatedBy": "SW10000001",  # Official CBDT [S][W][0-9]{8} pattern
                "JSONCreatedBy": "SW10000001",
                "JSONCreationDate": today.isoformat(),
                "IntermediaryCity": p.verification_place[:25],
                "Digest": "-",
            },
            "Form_ITR4": {
                "FormName": "ITR-4",
                "Description": "For Individuals, HUFs and Firms (other than LLP) u/s 44AD/44ADA/44AE",
                "AssessmentYear": filing.assessment_year.it_portal_code,
                "SchemaVer": "Ver1.0",
                "FormVer": "Ver1.0",
            },
            "PersonalInfo": personal_info,
            "FilingStatus": {
                "ReturnFileSec": 11,  # Section 139(1) Original Return
                "Form10IEAEarlierAYOldRegime": "NA",  # Default New Tax Regime u/s 115BAC
                "SeventhProvisio139": "N",
                "AsseseeRepFlg": "N",
                "ItrFilingDueDate": "2026-08-31",
            },
            "IncomeDeductions": {
                "IncomeFromBusinessProf": calc.declared_business_profit,
                "GrossSalary": 0,
                "NetSalary": 0,
                "DeductionUs16": 0,
                "IncomeFromSal": 0,
                "TotalIncomeChargeableUnHP": 0,
                "IncomeOthSrc": calc.other_income,
                "GrossTotIncome": calc.gross_total_income,
                "GrossTotIncomeIncLTCG112A": calc.gross_total_income,
                "UsrDeductUndChapVIA": _zero_chapter_via_block(),
                "DeductUndChapVIA": _zero_chapter_via_block(),
                "TotalIncome": calc.total_taxable_income,
            },
            "TaxComputation": {
                "TotalTaxPayable": calc.slab_tax_before_rebate,
                "Rebate87A": calc.rebate_87a + calc.marginal_relief,
                "TaxPayableOnRebate": calc.tax_after_rebate,
                "EducationCess": calc.health_education_cess,
                "GrossTaxLiability": calc.total_tax_liability,
                "NetTaxLiability": calc.total_tax_liability,
                "IntrstPay": {
                    "IntrstPayUs234A": 0,
                    "IntrstPayUs234B": 0,
                    "IntrstPayUs234C": 0,
                    "LateFilingFee234F": 0,
                },
                "TotTaxPlusIntrstPay": calc.total_tax_liability,
            },
            "TaxPaid": {
                "TaxesPaid": {
                    "AdvanceTax": 0,
                    "TDS": calc.total_tds_deducted,
                    "TCS": 0,
                    "SelfAssessmentTax": 0,
                    "TotalTaxesPaid": calc.total_tds_deducted,
                },
                "BalTaxPayable": calc.tax_payable,
            },
            "Refund": {
                "RefundDue": calc.refund_due,
                "BankAccountDtls": {
                    "AddtnlBankDetails": [
                        {
                            "IFSCCode": bank.ifsc_code,
                            "BankName": bank.bank_name[:125],
                            "BankAccountNo": bank.account_number,
                            "AccountType": bank.account_type,
                            "UseForRefund": "true",
                        }
                    ]
                },
            },
            "ScheduleBP": {
                "NatOfBus44AD": [
                    {
                        "NameOfBusiness": filing.business_name[:75],
                        "CodeAD": filing.business_code.value,
                        "Description": filing.business_description[:75],
                    }
                ],
                "PersumptiveInc44AD": {
                    "GrsTotalTrnOver": calc.total_gross_receipts,
                    "GrsTrnOverBank": calc.digital_gross_receipts,
                    "GrsTotalTrnOverInCash": calc.cash_gross_receipts,
                    "GrsTrnOverAnyOthMode": 0,
                    "PersumptiveInc44AD6Per": calc.presumptive_profit_digital_6pct,
                    "PersumptiveInc44AD8Per": calc.presumptive_profit_cash_8pct,
                    "TotPersumptiveInc44AD": calc.declared_business_profit,
                },
                "FinanclPartclrOfBusiness": {
                    "PartnerMemberOwnCapital": 0,
                    "SecuredLoans": 0,
                    "UnSecuredLoans": 0,
                    "Advances": 0,
                    "SundryCreditors": 0,
                    "OthrCurrLiab": 0,
                    "TotCapLiabilities": 0,
                    "FixedAssets": 0,
                    "Inventories": 0,
                    "SundryDebtors": 0,
                    "BalWithBanks": 0,
                    "CashInHand": 0,
                    "LoansAndAdvances": 0,
                    "OtherAssets": 0,
                    "TotalAssets": 0,
                },
            },
            "Verification": {
                "Declaration": {
                    "AssesseeVerName": p.full_name.upper()[:125],
                    "FatherName": p.father_name.upper()[:125],
                    "AssesseeVerPAN": p.pan,
                },
                "Capacity": "S",  # Self
                "Place": p.verification_place[:50],
            },
        }

        if filing.tds_entries:
            tds_rows = [
                {
                    "TANOfDeductor": entry.deductor_tan,
                    "TDSDeducted": entry.tds_deducted,
                    "TDSSection": CBDT_TDS_SECTION_MAP.get(entry.section, "94C"),
                    "TDSClaimed": entry.tds_deducted,
                    "GrossAmount": entry.gross_amount,
                    "HeadOfIncome": "BP",
                    "TDSCreditCarriedFwd": 0,
                }
                for entry in filing.tds_entries
            ]
            itr4_body["TDSonOthThanSals"] = {
                "TDSonOthThanSalDtls": tds_rows,
                "TotalTDSonOthThanSals": calc.total_tds_deducted,
            }

        payload: dict[str, Any] = {"ITR": {"ITR4": itr4_body}}
        self.validate(payload)
        return payload, calc

    def validate(self, payload: dict[str, Any]) -> None:
        """Validate payload strictly against CBDT's official JSON schema (Draft-04)."""
        validator_cls = jsonschema.validators.validator_for(self.schema)
        validator_cls(self.schema).validate(payload)
