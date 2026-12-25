"""Six pure deterministic tools invoked by TaxSaathi's Gemini conversational brain."""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from taxsaathi.core.calculator import TaxCalculator
from taxsaathi.core.guardrails import GuardrailEvaluator
from taxsaathi.core.models import (
    IFSC_REGEX,
    MAX_TAXPAYER_DOB,
    MIN_TAXPAYER_DOB,
    PAN_REGEX,
    PIN_REGEX,
    TAN_REGEX,
    AddressInfo,
    AssessmentYear,
    BankAccountInfo,
    BusinessNatureCode,
    ITR4FilingInput,
    PersonalDetails,
    TaxComputationInput,
    TaxpayerProfileFlags,
    TDSEntry,
    TDSSection,
)
from taxsaathi.core.tds_classifier import TDSClassifier
from taxsaathi.db.database import Database
from taxsaathi.db.models import AuditLog, EscalationCase, ExportRecord, ReminderOptIn
from taxsaathi.eri.gateway import ERIGateway
from taxsaathi.fsm.states import FSMState, SubStep
from taxsaathi.rag.retriever import TaxKnowledgeRAG
from taxsaathi.transport.privacy import hash_phone, mask_phone

# Official CBDT Income Tax Department StateCode enum (distinct from GST state codes!)
PIN_PREFIX_TO_ITD_STATE = {
    "11": "09",  # Delhi
    "12": "12", "13": "12",  # Haryana
    "14": "26", "15": "26", "16": "26",  # Punjab
    "17": "13",  # Himachal Pradesh
    "18": "14", "19": "14",  # Jammu & Kashmir
    "20": "31", "21": "31", "22": "31", "23": "31", "24": "31", "25": "31", "26": "31", "27": "31", "28": "31",  # UP
    "30": "27", "31": "27", "32": "27", "33": "27", "34": "27",  # Rajasthan
    "36": "11", "37": "11", "38": "11", "39": "11",  # Gujarat
    "40": "19", "41": "19", "42": "19", "43": "19", "44": "19",  # Maharashtra
    "45": "18", "46": "18", "47": "18", "48": "18",  # Madhya Pradesh
    "49": "33",  # Chhattisgarh
    "50": "36",  # Telangana
    "51": "02", "52": "02", "53": "02",  # Andhra Pradesh
    "56": "15", "57": "15", "58": "15", "59": "15",  # Karnataka
    "60": "29", "61": "29", "62": "29", "63": "29", "64": "29",  # Tamil Nadu
    "67": "16", "68": "16", "69": "16",  # Kerala
    "70": "32", "71": "32", "72": "32", "73": "32", "74": "32",  # West Bengal
    "75": "24", "76": "24", "77": "24",  # Odisha
    "78": "04",  # Assam
    "80": "05", "81": "05", "82": "05", "84": "05", "85": "05",  # Bihar
    "83": "35",  # Jharkhand
}


# 3-digit PIN prefix overrides for UTs and smaller states (verified against official CBDT StateCode enum)
PIN_PREFIX3_TO_ITD_STATE = {
    "160": "06",  # Chandigarh
    "194": "37",  # Ladakh
    "244": "34", "245": "34", "246": "34", "247": "34", "248": "34", "249": "34",  # Uttarakhand
    "262": "34", "263": "34",  # Uttarakhand
    "396": "07",  # Dadra & Nagar Haveli / Daman & Diu
    "403": "10",  # Goa
    "605": "25",  # Puducherry
    "682": "17",  # Lakshadweep
    "737": "28",  # Sikkim
    "744": "01",  # Andaman & Nicobar Islands
    "790": "03", "791": "03", "792": "03",  # Arunachal Pradesh
    "793": "21", "794": "21",  # Meghalaya
    "795": "20",  # Manipur
    "796": "22",  # Mizoram
    "797": "23", "798": "23",  # Nagaland
    "799": "30",  # Tripura
}


def resolve_state_code(pin_code: str) -> str:
    cleaned = pin_code.strip()
    if len(cleaned) >= 3 and cleaned[:3] in PIN_PREFIX3_TO_ITD_STATE:
        return PIN_PREFIX3_TO_ITD_STATE[cleaned[:3]]
    return PIN_PREFIX_TO_ITD_STATE.get(cleaned[:2], "19")


def sync_tds_entries(data: dict[str, Any], *, force_rebuild: bool = False) -> None:
    """Keep data['tds_entries'] synchronized with latest gross, TDS, platform, and TAN; omit phantom 0-TDS rows."""
    gross = int(data.get("digital_gross_receipts") or 0)
    tds = int(data.get("total_tds_deducted") or 0)
    existing = data.get("tds_entries") or []

    if tds <= 0:
        if force_rebuild or not existing or all(int(e.get("tds_deducted", 0)) == 0 for e in existing):
            data["tds_entries"] = []
        return

    if not force_rebuild and existing and sum(int(e.get("tds_deducted", 0)) for e in existing) == tds:
        return

    tan = str(data.get("deductor_tan") or "BLRB12345C").strip().upper()
    if not TAN_REGEX.match(tan):
        tan = "BLRB12345C"
    data["tds_entries"] = [
        TDSEntry(
            deductor_tan=tan,
            deductor_name=data.get("platform_name", "Gig Platform"),
            section=TDSSection.SEC_194C,
            gross_amount=gross,
            tds_deducted=tds,
        ).model_dump(mode="json")
    ]


REQUIRED_JSON_FIELDS = (
    ("platform_name", "Platform (Swiggy/Zomato/Uber/Ola)"),
    ("digital_gross_receipts", "Annual digital earnings (INR)"),
    ("total_tds_deducted", "Total TDS deducted (INR)"),
    ("first_name", "First name"),
    ("father_name", "Father's name"),
    ("pan", "10-character PAN"),
    ("dob", "Date of birth (YYYY-MM-DD)"),
    ("bank_name", "Bank name"),
    ("ifsc_code", "11-character IFSC code"),
    ("account_number", "Bank account number"),
    ("residence_no", "House/flat number"),
    ("locality_or_area", "Locality/area"),
    ("city_or_town", "City/town"),
    ("pin_code", "6-digit PIN code"),
)

TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {
        "name": "update_filing_profile",
        "description": (
            "Save and deterministically validate any rider details mentioned in conversation "
            "(readiness, consent, earnings, TDS, name, PAN, DOB, bank, address, language). "
            "Call this whenever the rider shares ANY new fact about themselves or their income."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "language": {"type": "string", "enum": ["en", "hinglish", "hi"]},
                "aadhaar_mobile_linked": {"type": "boolean"},
                "bank_prevalidated": {"type": "boolean"},
                "consent_given": {"type": "boolean"},
                "platform_name": {"type": "string", "description": "e.g. Swiggy, Zomato, Uber, Ola, Blinkit"},
                "digital_gross_receipts": {"type": "integer", "description": "Total annual digital payouts in INR (e.g. 4 lakh -> 400000)"},
                "cash_gross_receipts": {"type": "integer", "description": "Annual cash receipts in INR if any"},
                "total_tds_deducted": {"type": "integer", "description": "Total annual TDS deducted in INR"},
                "first_name": {"type": "string"},
                "last_name": {"type": "string"},
                "father_name": {"type": "string"},
                "pan": {"type": "string", "description": "10-character PAN like ABCDE1234F"},
                "dob": {"type": "string", "description": "Date of birth in YYYY-MM-DD format"},
                "bank_name": {"type": "string"},
                "ifsc_code": {"type": "string", "description": "11-character IFSC like SBIN0001234"},
                "account_number": {"type": "string"},
                "residence_no": {"type": "string"},
                "locality_or_area": {"type": "string"},
                "city_or_town": {"type": "string"},
                "pin_code": {"type": "string", "description": "6-digit Indian PIN code"},
                "email": {"type": "string", "description": "Optional rider email address"},
                "aadhaar_no": {"type": "string", "description": "Optional 12-digit Aadhaar number (never ask for Aadhaar OTP)"},
                "deductor_tan": {"type": "string", "description": "Optional 10-char platform TAN from Form 26AS"},
                "wants_actual_expenses": {"type": "boolean", "description": "True if rider asks to deduct petrol/servicing/actual expenses"},
                "has_complex_income": {"type": "boolean", "description": "True if rider mentions foreign assets, NRI, unlisted shares, or STCG/LTCG > 1.25L"},
            },
        },
    },
    {
        "name": "compute_tax_and_guardrails",
        "description": (
            "Run the deterministic AY 2026-27 Section 44AD tax calculator, 194C/194-O/206AA TDS diagnostics, "
            "and ITR-4 vs ITR-3 break-even guardrails. ALWAYS call this instead of doing math yourself!"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "wants_actual_expenses": {"type": "boolean"},
                "has_complex_income": {"type": "boolean"},
            },
        },
    },
    {
        "name": "search_tax_knowledge_base",
        "description": (
            "Search the curated AY 2026-27 gig-worker tax law VectorDB (RAG) to answer any rider doubt "
            "(20% vs 1% TDS, 194C vs 194-O, GST 20 lakh rule, petrol/ITR-3 vs ITR-4, Aadhaar OTP 30-day e-verify, "
            "refund timeline, prior-year 5-year 119(2)(b) condonation). ALWAYS call this for tax questions."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Concise search query capturing the rider's tax doubt"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "generate_itr4_json_and_handoff",
        "description": (
            "Build and schema-validate the official ITD-compatible ITR-4 JSON file + 5-Step Mobile Portal Handoff PDF "
            "(or simulated Mock ITR-V in mock mode). Call ONLY after readiness/consent are checked, all required fields "
            "are filled, and the rider confirms they want to generate the JSON."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "escalate_to_ca_dashboard",
        "description": "Flag a complex ITR-3, AIS mismatch, NRI, or unresolved case for human CA review on the dashboard.",
        "parameters": {
            "type": "object",
            "properties": {
                "case_type": {"type": "string", "enum": ["ITR3_COMPLEX", "AIS_MISMATCH", "TAX_DOUBT"]},
                "reason": {"type": "string"},
            },
            "required": ["case_type", "reason"],
        },
    },
    {
        "name": "reconcile_payouts_vs_ais",
        "description": (
            "Cross-check platform app payout summary against Form 26AS / AIS gross total. "
            "Detects 30-day monthly TDS reporting lag vs significant mismatch requiring CA review."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "app_reported_total": {"type": "integer", "description": "Annual total shown in Swiggy/Zomato/Uber app (INR)"},
                "ais_26as_total": {"type": "integer", "description": "Annual gross total shown in Form 26AS / AIS (INR)"},
            },
            "required": ["app_reported_total", "ais_26as_total"],
        },
    },
    {
        "name": "activate_post_filing_reminders",
        "description": "Enable or decline optional WhatsApp reminders for 30-day e-Verify deadline and 15-45 day refund tracking.",
        "parameters": {
            "type": "object",
            "properties": {
                "opt_in": {"type": "boolean"},
            },
            "required": ["opt_in"],
        },
    },
]


def compute_missing_fields(data: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    for key, label in REQUIRED_JSON_FIELDS:
        val = data.get(key)
        if key == "total_tds_deducted":
            if val is None:
                missing.append(f"{key} ({label})")
        elif not val:
            missing.append(f"{key} ({label})")
    if not data.get("consent_given"):
        missing.append("consent_given (explicit rider consent to generate zero-OTP ITR-4 JSON)")
    return missing


def derive_fsm_stage(data: dict[str, Any], current_state: str) -> tuple[str, str]:
    """Derive clean FSMStage + SubStep from current collected_data for /dashboard visibility."""
    if current_state in {
        FSMState.STATE_ESCALATED_CA_REVIEW.value,
        FSMState.STATE_POST_FILING_REMINDERS.value,
        "DELETED",
    }:
        return current_state, SubStep.ESCALATED.value if current_state == FSMState.STATE_ESCALATED_CA_REVIEW.value else SubStep.HANDOFF_DELIVERED.value

    if data.get("json_generated"):
        return FSMState.STATE_POST_FILING_REMINDERS.value, SubStep.HANDOFF_DELIVERED.value

    has_income = int(data.get("digital_gross_receipts") or 0) > 0 and data.get("total_tds_deducted") is not None
    if not has_income and not data.get("consent_given"):
        return FSMState.STATE_READINESS_AND_CONSENT.value, SubStep.GREET_LANGUAGE.value
    if not has_income:
        return FSMState.STATE_DOCUMENT_OR_CHAT_INTAKE.value, SubStep.AWAIT_DOC_OR_MANUAL.value

    missing = compute_missing_fields(data)
    if not missing:
        return FSMState.STATE_CONFIRM_DETAILS_AND_CALC.value, SubStep.CONFIRM_SUMMARY.value
    if data.get("tax_computed"):
        return FSMState.STATE_CONFIRM_DETAILS_AND_CALC.value, SubStep.COLLECT_NAME_FATHER.value
    return FSMState.STATE_RECONCILE_AND_GUARDRAILS.value, SubStep.CHECK_ACTUAL_EXPENSES_OR_COMPLEX.value


class DeterministicToolExecutor:
    """Executes the 6 deterministic tools with strict statutory & schema validation."""

    def __init__(self, db: Database, rag: TaxKnowledgeRAG, eri_gateway: ERIGateway) -> None:
        self.db = db
        self.rag = rag
        self.eri_gateway = eri_gateway

    def execute(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        phone: str,
        data: dict[str, Any],
        language: str,
        request_base_url: str | None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Run a deterministic tool; returns (tool_response_for_llm, side_effects_dict)."""
        side_effects: dict[str, Any] = {}

        if tool_name == "update_filing_profile":
            resp = self._tool_update_profile(args, data, side_effects)
            return resp, side_effects

        if tool_name == "compute_tax_and_guardrails":
            resp = self._tool_compute_tax(args, phone, data, side_effects)
            return resp, side_effects

        if tool_name == "search_tax_knowledge_base":
            resp = self._tool_search_rag(args, phone, language, side_effects)
            return resp, side_effects

        if tool_name == "generate_itr4_json_and_handoff":
            resp = self._tool_generate_json(phone, data, request_base_url, side_effects)
            return resp, side_effects

        if tool_name == "escalate_to_ca_dashboard":
            resp = self._tool_escalate_ca(args, phone, data, side_effects)
            return resp, side_effects

        if tool_name == "reconcile_payouts_vs_ais":
            resp = self._tool_reconcile_ais(args, phone, data, side_effects)
            return resp, side_effects

        if tool_name == "activate_post_filing_reminders":
            resp = self._tool_reminders(args, phone, side_effects)
            return resp, side_effects

        return {"error": f"Unknown tool: {tool_name}"}, side_effects

    def _tool_update_profile(
        self,
        args: dict[str, Any],
        data: dict[str, Any],
        side_effects: dict[str, Any],
    ) -> dict[str, Any]:
        saved: dict[str, Any] = {}
        errors: list[str] = []

        if lang := args.get("language"):
            if lang in {"en", "hinglish", "hi"}:
                side_effects["language"] = lang
                saved["language"] = lang

        for bool_key in ("aadhaar_mobile_linked", "bank_prevalidated", "consent_given", "wants_actual_expenses", "has_complex_income"):
            if bool_key in args and args[bool_key] is not None:
                data[bool_key] = bool(args[bool_key])
                saved[bool_key] = data[bool_key]
                if bool_key == "consent_given":
                    side_effects["consent_given"] = data[bool_key]

        if plat := args.get("platform_name"):
            plat_str = str(plat).strip()
            data["platform_name"] = plat_str
            saved["platform_name"] = plat_str
            low = plat_str.lower()
            if any(k in low for k in ("uber", "ola", "rapido", "cab", "auto")):
                data["business_code"] = BusinessNatureCode.PASSENGER_TRANSPORT.value
            elif any(k in low for k in ("swiggy", "zomato", "blinkit", "zepto", "dunzo", "delivery")):
                data["business_code"] = BusinessNatureCode.COURIER_DELIVERY.value
            else:
                data["business_code"] = BusinessNatureCode.OTHER_LOGISTICS.value

        for int_key in ("digital_gross_receipts", "cash_gross_receipts", "total_tds_deducted"):
            if int_key in args and args[int_key] is not None:
                try:
                    val = int(round(float(args[int_key])))
                    if val < 0:
                        errors.append(f"{int_key} cannot be negative")
                    else:
                        data[int_key] = val
                        saved[int_key] = val
                except (ValueError, TypeError):
                    errors.append(f"{int_key} must be a valid number in INR")

        for str_key in ("first_name", "last_name", "father_name", "bank_name", "residence_no", "locality_or_area", "city_or_town"):
            if args.get(str_key):
                cleaned = str(args[str_key]).strip()
                data[str_key] = cleaned
                saved[str_key] = cleaned

        # Split full name if LLM put "Ravi Kumar" into first_name without last_name
        if data.get("first_name") and " " in data["first_name"] and not data.get("last_name"):
            parts = data["first_name"].split()
            data["first_name"] = parts[0]
            data["last_name"] = " ".join(parts[1:])

        if pan_raw := args.get("pan"):
            pan = str(pan_raw).strip().upper().replace(" ", "")
            if PAN_REGEX.match(pan):
                data["pan"] = pan
                saved["pan"] = f"{pan[:2]}XXXXX{pan[-3:]}"
            else:
                errors.append(f"Invalid PAN format '{pan_raw}'. PAN must be 10 characters like ABCDE1234F (5 letters, 4 digits, 1 letter).")

        if dob_raw := args.get("dob"):
            dob_str = str(dob_raw).strip()
            if re.match(r"^\d{2}[/-]\d{2}[/-]\d{4}$", dob_str):
                dd, mm, yyyy = re.split(r"[/-]", dob_str)
                dob_str = f"{yyyy}-{mm}-{dd}"
            try:
                parsed_dob = date.fromisoformat(dob_str)
                if not (MIN_TAXPAYER_DOB <= parsed_dob <= MAX_TAXPAYER_DOB):
                    errors.append(
                        f"DOB '{dob_raw}' is outside the valid adult taxpayer range "
                        f"({MIN_TAXPAYER_DOB.isoformat()} to {MAX_TAXPAYER_DOB.isoformat()})."
                    )
                else:
                    data["dob"] = parsed_dob.isoformat()
                    saved["dob"] = data["dob"]
            except ValueError:
                errors.append(f"Invalid DOB '{dob_raw}'. Please confirm day, month, and year of birth.")

        if ifsc_raw := args.get("ifsc_code"):
            ifsc = str(ifsc_raw).strip().upper().replace(" ", "")
            if IFSC_REGEX.match(ifsc):
                data["ifsc_code"] = ifsc
                saved["ifsc_code"] = ifsc
            else:
                errors.append(f"Invalid IFSC '{ifsc_raw}'. IFSC must be 11 characters with '0' as the 5th character (e.g. SBIN0001234).")

        if acct_raw := args.get("account_number"):
            acct = re.sub(r"\s+", "", str(acct_raw))
            if acct.isalnum() and 6 <= len(acct) <= 20 and set(acct) != {"0"}:
                data["account_number"] = acct
                saved["account_number"] = f"XXXX{acct[-4:]}"
            else:
                errors.append("Bank account number must be 6–20 non-zero digits/alphanumeric characters.")

        if pin_raw := args.get("pin_code"):
            pin = str(pin_raw).strip()
            if PIN_REGEX.match(pin):
                data["pin_code"] = pin
                saved["pin_code"] = pin
            else:
                errors.append(f"Invalid PIN code '{pin_raw}'. Must be a 6-digit Indian PIN code.")

        if email_raw := args.get("email"):
            em = str(email_raw).strip()
            if re.match(r"^[.\w\-]+@[\w\-]+(\.[\w\-]+)+$", em):
                data["email"] = em
                saved["email"] = em
            else:
                errors.append(f"Invalid email address '{email_raw}'.")

        if aadhaar_raw := args.get("aadhaar_no"):
            digits = re.sub(r"\D", "", str(aadhaar_raw))
            if len(digits) == 12:
                data["aadhaar_no"] = digits
                saved["aadhaar_no"] = f"XXXXXXXX{digits[-4:]}"
            else:
                errors.append("Aadhaar number must be exactly 12 digits.")

        if tan_raw := args.get("deductor_tan"):
            tan = str(tan_raw).strip().upper()
            if TAN_REGEX.match(tan):
                data["deductor_tan"] = tan
                saved["deductor_tan"] = tan
            else:
                errors.append(
                    f"Invalid TAN '{tan_raw}' (must start with a valid ITD city code like BLR, MUM, DEL, HYD + 1 letter + 5 digits + 1 letter)."
                )

        if any(k in saved for k in ("digital_gross_receipts", "total_tds_deducted", "platform_name", "deductor_tan")):
            sync_tds_entries(data, force_rebuild=True)

        missing = compute_missing_fields(data)
        return {
            "status": "ok" if not errors else "partial_with_errors",
            "saved": saved,
            "validation_errors": errors,
            "missing_for_json": missing,
            "ready_to_generate": len(missing) == 0,
        }

    def _tool_compute_tax(
        self,
        args: dict[str, Any],
        phone: str,
        data: dict[str, Any],
        side_effects: dict[str, Any],
    ) -> dict[str, Any]:
        gross = int(data.get("digital_gross_receipts") or 0)
        cash = int(data.get("cash_gross_receipts") or 0)
        tds = int(data.get("total_tds_deducted") or 0)
        if gross <= 0 and cash <= 0:
            return {"error": "Ask the rider for their annual earnings first before computing tax."}

        # Keep TDS entries synced for diagnostics (empty when total_tds_deducted == 0)
        sync_tds_entries(data)
        entries = [TDSEntry(**e) for e in data.get("tds_entries", [])]
        diag = TDSClassifier.diagnose(entries)

        wants_exp = bool(args.get("wants_actual_expenses", data.get("wants_actual_expenses", False)))
        has_complex = bool(args.get("has_complex_income", data.get("has_complex_income", False)))

        calc = TaxCalculator.calculate(
            TaxComputationInput(
                assessment_year=AssessmentYear.AY_2026_27,
                digital_gross_receipts=gross,
                cash_gross_receipts=cash,
                total_tds_deducted=tds,
            )
        )
        guardrail = GuardrailEvaluator.evaluate(
            digital_gross_receipts=gross,
            cash_gross_receipts=cash,
            total_tds_deducted=tds,
            flags=TaxpayerProfileFlags(
                wants_actual_expense_deductions=wants_exp,
                has_foreign_assets_or_income=has_complex,
                has_capital_gains_stcg_or_ltcg_above_125k=has_complex,
            ),
        )
        data["tax_computed"] = True

        if guardrail.escalate_to_ca:
            side_effects["force_fsm_state"] = FSMState.STATE_ESCALATED_CA_REVIEW.value
            with self.db.session() as db_sess:
                db_sess.add(
                    EscalationCase(
                        phone_hash=hash_phone(phone),
                        phone_masked=mask_phone(phone),
                        case_type="ITR3_COMPLEX",
                        summary="; ".join(guardrail.reasons),
                        payload_json=json.dumps({"gross": gross, "tds": tds, "reasons": guardrail.reasons}),
                    )
                )

        return {
            "assessment_year": "AY 2026-27 (FY 2025-26)",
            "digital_gross_receipts": calc.digital_gross_receipts,
            "cash_gross_receipts": calc.cash_gross_receipts,
            "declared_profit_sec_44ad": calc.declared_business_profit,
            "total_tax_liability": calc.total_tax_liability,
            "tax_payable": calc.tax_payable,
            "total_tds_deducted": calc.total_tds_deducted,
            "refund_due": calc.refund_due,
            "has_206aa_20pct_alert": diag.has_206aa_no_pan_deduction,
            "tds_alerts": diag.alerts,
            "prior_year_recovery_note": diag.prior_year_recovery_note,
            "eligible_for_itr4": guardrail.eligible_for_itr4,
            "escalate_to_ca": guardrail.escalate_to_ca,
            "guardrail_reasons": guardrail.reasons,
            "guardrail_advisories": guardrail.advisories,
        }

    def _tool_search_rag(
        self,
        args: dict[str, Any],
        phone: str,
        language: str,
        side_effects: dict[str, Any],
    ) -> dict[str, Any]:
        query = str(args.get("query", "")).strip()
        chunks = self.rag.retrieve(query)
        top_score = chunks[0].score if chunks else 0.0
        threshold = self.rag.settings.rag_min_confidence

        if not chunks or top_score < threshold:
            with self.db.session() as db_sess:
                db_sess.add(
                    EscalationCase(
                        phone_hash=hash_phone(phone),
                        phone_masked=mask_phone(phone),
                        case_type="TAX_DOUBT",
                        summary=f"Unanswered doubt: {query[:180]}",
                        payload_json=json.dumps({"question": query, "confidence": top_score}),
                    )
                )
            side_effects["rag_sources"] = []
            side_effects["rag_confidence"] = top_score
            return {
                "abstain": True,
                "escalated_to_ca": True,
                "confidence": top_score,
                "instruction": (
                    "This question is outside our curated AY 2026-27 gig-worker ITR-4 knowledge base. "
                    "Do NOT guess! Politely tell the rider you specialize in gig-worker ITR-4 rules and "
                    "have flagged their question for a human Tax Expert (CA) on our dashboard."
                ),
            }

        sources = list(dict.fromkeys(c.source_file for c in chunks))
        side_effects["rag_sources"] = sources
        side_effects["rag_confidence"] = top_score
        return {
            "abstain": False,
            "confidence": top_score,
            "sources": sources,
            "curated_facts": [
                {"title": c.title, "section": c.section_heading, "content": c.content}
                for c in chunks[:2]
            ],
        }

    def _tool_generate_json(
        self,
        phone: str,
        data: dict[str, Any],
        request_base_url: str | None,
        side_effects: dict[str, Any],
    ) -> dict[str, Any]:
        missing = compute_missing_fields(data)
        if missing:
            return {
                "generated": False,
                "error": "Cannot generate ITR-4 JSON yet — some required details are still missing.",
                "missing_fields": missing,
            }

        # Re-run deterministic guardrail check as a hard safety gate
        gross = int(data.get("digital_gross_receipts") or 0)
        cash = int(data.get("cash_gross_receipts") or 0)
        tds = int(data.get("total_tds_deducted") or 0)
        guardrail = GuardrailEvaluator.evaluate(
            digital_gross_receipts=gross,
            cash_gross_receipts=cash,
            total_tds_deducted=tds,
            flags=TaxpayerProfileFlags(
                wants_actual_expense_deductions=bool(data.get("wants_actual_expenses", False)),
                has_foreign_assets_or_income=bool(data.get("has_complex_income", False)),
                has_capital_gains_stcg_or_ltcg_above_125k=bool(data.get("has_complex_income", False)),
            ),
        )
        if guardrail.escalate_to_ca:
            side_effects["force_fsm_state"] = FSMState.STATE_ESCALATED_CA_REVIEW.value
            return {
                "generated": False,
                "escalate_to_ca": True,
                "reasons": guardrail.reasons,
            }

        sync_tds_entries(data)
        entries = [TDSEntry(**e) for e in data.get("tds_entries", [])]
        biz_code_val = data.get("business_code", BusinessNatureCode.COURIER_DELIVERY.value)

        filing = ITR4FilingInput(
            assessment_year=AssessmentYear.AY_2026_27,
            personal=PersonalDetails(
                first_name=data["first_name"],
                last_name=data.get("last_name") or data["first_name"],
                father_name=data["father_name"],
                pan=data["pan"],
                dob=date.fromisoformat(data["dob"]),
                mobile=phone[-10:].zfill(10),
                email=data.get("email", "rider@example.com"),
                aadhaar_no=data.get("aadhaar_no"),
                address=AddressInfo(
                    residence_no=data["residence_no"],
                    locality_or_area=data["locality_or_area"],
                    city_or_town=data["city_or_town"],
                    state_code=resolve_state_code(data["pin_code"]),
                    pin_code=data["pin_code"],
                ),
                bank_account=BankAccountInfo(
                    ifsc_code=data["ifsc_code"],
                    bank_name=data["bank_name"],
                    account_number=data["account_number"],
                    is_prevalidated=bool(data.get("bank_prevalidated", True)),
                ),
                verification_place=data["city_or_town"],
            ),
            business_name=f"{data.get('platform_name', 'Gig')} Partner Services",
            business_code=BusinessNatureCode(biz_code_val),
            digital_gross_receipts=gross,
            cash_gross_receipts=cash,
            tds_entries=entries,
        )

        result = self.eri_gateway.process_return(filing, base_url=request_base_url)
        data["json_generated"] = True
        data["json_file_path"] = str(result.json_file_path) if result.json_file_path else ""
        data["pdf_file_path"] = str(result.pdf_file_path) if result.pdf_file_path else ""

        with self.db.session() as db_sess:
            db_sess.add(
                ExportRecord(
                    token=result.export_token or f"tok-{phone}",
                    phone_hash=hash_phone(phone),
                    phone_masked=mask_phone(phone),
                    pan_masked=filing.personal.masked_pan,
                    assessment_year=filing.assessment_year.value,
                    eri_mode=result.mode,
                    json_path=data["json_file_path"],
                    pdf_path=data["pdf_file_path"],
                    refund_due=result.computation.refund_due,
                    acknowledgement_no=result.acknowledgement_no or "",
                )
            )

        side_effects["force_fsm_state"] = FSMState.STATE_POST_FILING_REMINDERS.value
        side_effects["document_url"] = result.pdf_download_url
        side_effects["document_filename"] = result.pdf_file_path.name if result.pdf_file_path else None
        side_effects["json_download_url"] = result.json_download_url
        side_effects["pdf_download_url"] = result.pdf_download_url
        side_effects["eri_mode"] = result.mode
        side_effects["acknowledgement_no"] = result.acknowledgement_no
        side_effects["refund_due"] = result.computation.refund_due

        return {
            "generated": True,
            "mode": result.mode,
            "declared_profit": result.computation.declared_business_profit,
            "tax_payable": result.computation.tax_payable,
            "refund_due": result.computation.refund_due,
            "acknowledgement_no": result.acknowledgement_no,
            "instruction": (
                "Confirm briefly in 1–2 calm lines that their validated ITR-4 JSON and 5-Step Handoff PDF are ready, "
                "and ask if they want 30-day e-Verify & refund WhatsApp reminders. "
                "Do NOT paste the URLs or 5 steps yourself — the system appends the exact signed links and 5-step guide automatically."
            ),
        }

    def _tool_escalate_ca(
        self,
        args: dict[str, Any],
        phone: str,
        data: dict[str, Any],
        side_effects: dict[str, Any],
    ) -> dict[str, Any]:
        case_type = str(args.get("case_type", "ITR3_COMPLEX"))
        reason = str(args.get("reason", "Complex case flagged for CA review"))
        with self.db.session() as db_sess:
            db_sess.add(
                EscalationCase(
                    phone_hash=hash_phone(phone),
                    phone_masked=mask_phone(phone),
                    case_type=case_type,
                    summary=reason[:250],
                    payload_json=json.dumps({"reason": reason, "gross": data.get("digital_gross_receipts", 0)}),
                )
            )
            db_sess.add(
                AuditLog(
                    phone_hash=hash_phone(phone),
                    event_type="CA_ESCALATED",
                    state_after=FSMState.STATE_ESCALATED_CA_REVIEW.value,
                    details_json=json.dumps({"case_type": case_type, "reason": reason}),
                )
            )
        side_effects["force_fsm_state"] = FSMState.STATE_ESCALATED_CA_REVIEW.value
        return {"escalated": True, "case_type": case_type, "message": "Case logged on CA Review Dashboard."}

    def _tool_reconcile_ais(
        self,
        args: dict[str, Any],
        phone: str,
        data: dict[str, Any],
        side_effects: dict[str, Any],
    ) -> dict[str, Any]:
        app_total = int(round(float(args.get("app_reported_total", 0))))
        ais_total = int(round(float(args.get("ais_26as_total", 0))))
        rec = TDSClassifier.reconcile_app_vs_ais(app_reported_total=app_total, ais_26as_total=ais_total)
        if rec.escalate_to_ca:
            side_effects["force_fsm_state"] = FSMState.STATE_ESCALATED_CA_REVIEW.value
            with self.db.session() as db_sess:
                db_sess.add(
                    EscalationCase(
                        phone_hash=hash_phone(phone),
                        phone_masked=mask_phone(phone),
                        case_type="AIS_MISMATCH",
                        summary=f"App ₹{app_total:,} vs AIS/26AS ₹{ais_total:,} ({rec.difference_pct:.1f}% gap)",
                        payload_json=json.dumps(rec.model_dump()),
                    )
                )
        elif rec.likely_reporting_lag:
            data["digital_gross_receipts"] = max(app_total, ais_total)
        return rec.model_dump()

    def _tool_reminders(
        self,
        args: dict[str, Any],
        phone: str,
        side_effects: dict[str, Any],
    ) -> dict[str, Any]:
        opt_in = bool(args.get("opt_in", True))
        with self.db.session() as db_sess:
            for r_type in ("30_day_everify", "refund_15_45_day", "july_31_deadline"):
                existing = (
                    db_sess.query(ReminderOptIn)
                    .filter(ReminderOptIn.phone_number == phone, ReminderOptIn.reminder_type == r_type)
                    .first()
                )
                if existing is not None:
                    existing.active = opt_in
                elif opt_in:
                    db_sess.add(ReminderOptIn(phone_number=phone, reminder_type=r_type, active=True))
        return {"reminders_active": opt_in}
