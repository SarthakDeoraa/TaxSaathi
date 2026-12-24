"""Unit tests for official ITD-compatible ITR-4 JSON builder and schema validator."""

from datetime import date

import pytest

from taxsaathi.core.itr4_builder import ITR4SchemaBuilder
from taxsaathi.core.models import (
    AddressInfo,
    AssessmentYear,
    BankAccountInfo,
    BusinessNatureCode,
    ITR4FilingInput,
    PersonalDetails,
    TDSEntry,
    TDSSection,
)


def _sample_filing() -> ITR4FilingInput:
    return ITR4FilingInput(
        assessment_year=AssessmentYear.AY_2026_27,
        personal=PersonalDetails(
            first_name="Ravi",
            last_name="Kumar",
            father_name="Suresh Kumar",
            pan="ABCDE1234F",
            dob=date(1996, 5, 14),
            mobile="9876543210",
            email="ravi.kumar@example.com",
            aadhaar_last4="4321",
            address=AddressInfo(
                residence_no="14B",
                road_or_street="MG Road",
                locality_or_area="Indiranagar",
                city_or_town="Bengaluru",
                state_code="15",  # Official ITD StateCode for Karnataka
                pin_code="560038",
            ),
            bank_account=BankAccountInfo(
                ifsc_code="SBIN0001234",
                bank_name="State Bank of India",
                account_number="123456789012",
            ),
            verification_place="Bengaluru",
        ),
        business_name="Swiggy Delivery Partner",
        business_code=BusinessNatureCode.COURIER_DELIVERY,
        digital_gross_receipts=4_00_000,
        cash_gross_receipts=0,
        tds_entries=[
            TDSEntry(
                deductor_tan="BLRB12345C",
                deductor_name="Bundl Technologies Pvt Ltd",
                section=TDSSection.SEC_194C,
                gross_amount=4_00_000,
                tds_deducted=4_000,
            )
        ],
    )


def test_itr4_builder_produces_official_cbdt_schema_valid_json() -> None:
    builder = ITR4SchemaBuilder()
    payload, calc = builder.build(_sample_filing(), creation_date=date(2026, 7, 15))

    itr4 = payload["ITR"]["ITR4"]
    assert itr4["Form_ITR4"]["FormName"] == "ITR-4"
    assert itr4["Form_ITR4"]["AssessmentYear"] == "2026"
    assert itr4["FilingStatus"]["Form10IEAEarlierAYOldRegime"] == "NA"
    assert itr4["FilingStatus"]["ItrFilingDueDate"] == "2026-08-31"
    assert itr4["PersonalInfo"]["Address"]["StateCode"] == "15"
    assert isinstance(itr4["PersonalInfo"]["Address"]["MobileNo"], int)
    assert itr4["ScheduleBP"]["NatOfBus44AD"][0]["CodeAD"] == "12001"
    assert itr4["ScheduleBP"]["PersumptiveInc44AD"]["GrsTrnOverBank"] == 4_00_000
    assert itr4["ScheduleBP"]["PersumptiveInc44AD"]["TotPersumptiveInc44AD"] == 24_000
    assert itr4["ScheduleBP"]["FinanclPartclrOfBusiness"]["TotalAssets"] == 0
    assert itr4["Refund"]["RefundDue"] == 4_000
    assert itr4["TDSonOthThanSals"]["TDSonOthThanSalDtls"][0]["TDSSection"] == "94C"
    assert itr4["TDSonOthThanSals"]["TotalTDSonOthThanSals"] == 4_000
    assert calc.refund_due == 4_000


def test_invalid_pan_and_ifsc_rejected() -> None:
    with pytest.raises(ValueError, match="Invalid PAN"):
        PersonalDetails(
            first_name="Ravi",
            last_name="Kumar",
            father_name="Suresh Kumar",
            pan="INVALID123",
            dob=date(1996, 5, 14),
            mobile="9876543210",
            address=AddressInfo(
                residence_no="1",
                locality_or_area="Area",
                city_or_town="City",
                pin_code="560038",
            ),
            bank_account=BankAccountInfo(
                ifsc_code="SBIN0001234",
                bank_name="SBI",
                account_number="12345678",
            ),
        )

    with pytest.raises(ValueError, match="Invalid IFSC"):
        BankAccountInfo(
            ifsc_code="BADIFSC",
            bank_name="SBI",
            account_number="12345678",
        )
