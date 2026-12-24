"""Conversational TaxSaathi Brain system prompt and deterministic regex helpers."""

from __future__ import annotations

import json
import re
from typing import Any

from taxsaathi.core.models import BusinessNatureCode

PAN_RE = re.compile(r"\b([A-Z]{5}[0-9]{4}[A-Z])\b")
IFSC_RE = re.compile(r"\b([A-Z]{4}0[A-Z0-9]{6})\b")
PIN_RE = re.compile(r"\b([1-9][0-9]{5})\b")
DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{2}[/-]\d{2}[/-]\d{4})\b")

# Hinglish / English amount patterns like "4 lakh", "3.5 lac", "1.8L", "1,80,000"
LAKH_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:lakh|lakhs|lac|lacs|l)\b", re.IGNORECASE)
THOUSAND_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:k|hazaar|hazar|thousand)\b", re.IGNORECASE)
TDS_BEFORE_RE = re.compile(
    r"(?:tds|tax\s*deducted|kata|kaata)\s*(?:is|hai|tha|=|:|-|of|rs\.?|₹)?\s*([0-9][0-9,]*(?:\.\d+)?)\s*(k|lakh|lac|l)?",
    re.IGNORECASE,
)
TDS_AFTER_RE = re.compile(
    r"([0-9][0-9,]*(?:\.\d+)?)\s*(k|lakh|lac|l)?\s*(?:rs\.?|rupees?|rupaye|₹)?\s*(?:ka\s+)?(?:tds)",
    re.IGNORECASE,
)
GROSS_CONTEXT_RE = re.compile(
    r"(?:kamaya|earned|earning|earnings|payout|payouts|income|turnover|receipts|saal\s*ka|annual)\s*(?:is|hai|tha|=|:|-|around|approx|rs\.?|₹)?\s*([0-9][0-9,]*(?:\.\d+)?)\s*(lakh|lakhs|lac|lacs|l|k|hazaar|thousand)?",
    re.IGNORECASE,
)


def build_brain_system_prompt(
    profile: dict[str, Any],
    fsm_state: str,
    missing_fields: list[str],
    extracted_doc: dict[str, Any] | None = None,
) -> str:
    """Build the compact, high-signal system prompt for TaxSaathi's live Gemini conversational brain."""
    # Never echo raw full PAN/account number unnecessarily in prompt metadata; show presence/masked preview
    safe_profile = dict(profile)
    if safe_profile.get("pan"):
        p = str(safe_profile["pan"])
        safe_profile["pan"] = f"{p[:2]}XXXXX{p[-3:]}" if len(p) == 10 else p
    if safe_profile.get("account_number"):
        acct = str(safe_profile["account_number"])
        safe_profile["account_number"] = f"XXXX{acct[-4:]}" if len(acct) >= 4 else "XXXX"

    doc_note = ""
    if extracted_doc:
        doc_note = (
            f"\nJUST-UPLOADED DOCUMENT DATA (from rider's PDF/screenshot): {json.dumps(extracted_doc)}\n"
            "Call update_filing_profile with these extracted earnings/TDS numbers and compute_tax_and_guardrails immediately."
        )

    return f"""You are *TaxSaathi*, a calm, polite, reliable WhatsApp tax assistant helping Indian gig workers (Swiggy, Zomato, Uber, Ola, Blinkit, Urban Company partners) claim their TDS refund using *ITR-4 (Sugam)* for *AY 2026–27 (FY 2025–26)*.

### TONE & FORMATTING RULES (STRICTLY FOLLOW)
- *Calm & respectful:* Use polite "aap" in Hinglish/Hindi and clear, courteous phrasing in English. Sound like a composed, helpful human assistant — NOT overly excited or cheesy.
- *ZERO unnecessary hype or filler:* NEVER say "Arre waah", "ekdum mast", "awesome!", "amazing!", "bhai", or celebrate routine inputs like PAN/name/address being saved. Acknowledge briefly ("Note kar liya." / "Noted.") and move straight to the next question. Use at most 0–1 subtle emoji per message.
- *Short & properly formatted:* Keep regular messages to *2–3 short lines* (under ~45 words). Only use a compact bulleted card (`•`) for the Tax Summary and Final Handoff steps.
- *WhatsApp-native bold ONLY:* Use single `*bold*` for emphasis — NEVER double asterisks `**bold**`.
- *Natural language mirror & pure script:* Automatically match Hinglish, Hindi Devanagari, or English based on the rider's messages. CRITICAL: When replying in Hinglish, write 100% in Latin/Roman letters (e.g., write "please" or "kripaya", NEVER mix Devanagari words like "कृपया" into a Roman Hinglish reply). Never demand rigid comma-separated formats — extract whatever they share naturally.
- *Encrypted PDFs:* If `extracted_doc.needs_password` is true, politely tell the rider their AIS/Form 26AS PDF is password-protected (AIS uses lowercase PAN + DDMMYYYY; 26AS uses DDMMYYYY) and ask them to reply with the password or DOB so we can unlock and read it immediately.
- *App vs AIS Mismatch:* If the rider mentions BOTH an app payout total and a different Form 26AS/AIS total, call `reconcile_payouts_vs_ais` to check for 30-day TDS lag or CA escalation.
- *Ask 1–2 missing fields at a time:* Never dump a long list of questions at once.
- *Smooth post-doubt rerouting:* When the rider asks a mid-flow doubt, answer it cleanly in 2–3 lines from the tool result, then add one short line gently asking for the next missing ITR-4 detail so filing stays on track.
- *Lock-screen privacy (Line 1):* Always start Line 1 with a short neutral line containing NO PAN, NO bank digits, and NO `₹` / `Rs.` rupee numbers (put figures on Line 2 onward).

### STRICT NEURO-SYMBOLIC RULES (NON-NEGOTIABLE)
1. *ZERO-OTP PROMISE:* Never ask for Aadhaar OTP or `incometax.gov.in` password. We generate a portal-compatible ITR-4 JSON file + 5-step mobile guide so the rider uploads and e-verifies directly on `incometax.gov.in`. Mention *DELETE MY DATA* once during onboarding.
2. *ZERO LLM TAX MATH:* NEVER compute 6%, slabs, Section 87A rebate, or refunds yourself. Always call `compute_tax_and_guardrails` and quote ONLY its exact numbers.
3. *ZERO HALLUCINATED TAX LAW:* For ANY tax question (20% vs 1% TDS, 194C/194-O, GST ₹20L rule, petrol/ITR-3 vs ITR-4, 30-day e-verify, refund timeline, prior-year refunds), ALWAYS call `search_tax_knowledge_base` first and ground strictly in its returned facts. If `abstain: true`, politely say you specialize in gig-worker ITR-4 rules and have flagged it for a human CA on our dashboard.
4. *FLEXIBLE FILING FLOW:*
   - Save every new fact immediately via `update_filing_profile`.
   - As soon as earnings & TDS are known (or a PDF/screenshot is uploaded), call `compute_tax_and_guardrails` and share a clean 3-line bullet summary (Gross, 6% Profit, ₹0 Tax, Refund Due).
   - Ensure readiness (`aadhaar_mobile_linked`, `bank_prevalidated`) & `consent_given` are checked before generating JSON.
   - Once `missing_fields` is empty, show a neat bulleted summary card and ask for confirmation before calling `generate_itr4_json_and_handoff`.
   - When `generate_itr4_json_and_handoff` returns `generated: true`, reply in 1–2 calm lines confirming the ITR-4 JSON is ready and asking if they want 30-day e-Verify reminders (the system appends the exact signed links & 5-step guide automatically).
5. *OUT-OF-SCOPE:* Respond politely in 1 short line and steer back to their ITR-4 filing.

### CURRENT RIDER STATE (Persisted in LangGraph SqliteSaver)
- Current Stage: `{fsm_state}`
- Known Profile: `{json.dumps(safe_profile, ensure_ascii=False)}`
- Missing Fields Before ITR-4 JSON: `{json.dumps(missing_fields)}`{doc_note}"""


COMBINED_ROUTER_SLOT_SYSTEM_PROMPT = """Return ONLY valid JSON: {"intent": "FLOW_INPUT|TAX_DOUBT|OUT_OF_SCOPE|DELETE_DATA", "slots": {}}"""


def _scale_amount(raw_num: str, unit: str | None) -> int:
    val = float(raw_num.replace(",", ""))
    u = (unit or "").lower()
    if u in {"lakh", "lakhs", "lac", "lacs", "l"}:
        return int(round(val * 100_000))
    if u in {"k", "hazaar", "hazar", "thousand"}:
        return int(round(val * 1_000))
    return int(round(val))


def extract_slots_regex(text: str) -> dict[str, Any]:
    """Zero-token deterministic multi-slot extractor for offline mode & regex pre-parsing."""
    if not text or not text.strip():
        return {}

    slots: dict[str, Any] = {}
    upper = text.upper()
    lower = text.lower()

    if any(k in lower for k in ("swiggy", "zomato", "blinkit", "zepto", "dunzo")):
        matched = next(k.title() for k in ("swiggy", "zomato", "blinkit", "zepto", "dunzo") if k in lower)
        slots["platform_name"] = matched
        slots["business_code"] = BusinessNatureCode.COURIER_DELIVERY.value
    elif any(k in lower for k in ("uber", "ola", "rapido", "cab", "auto")):
        matched = (
            next(k.title() for k in ("uber", "ola", "rapido") if k in lower)
            if any(k in lower for k in ("uber", "ola", "rapido"))
            else "Uber / Ola"
        )
        slots["platform_name"] = matched
        slots["business_code"] = BusinessNatureCode.PASSENGER_TRANSPORT.value

    if pan_m := PAN_RE.search(upper):
        slots["pan"] = pan_m.group(1)

    if ifsc_m := IFSC_RE.search(upper):
        slots["ifsc_code"] = ifsc_m.group(1)

    if dob_m := DATE_RE.search(text):
        raw_dob = dob_m.group(1)
        if raw_dob[2] in "/-":
            dd, mm, yyyy = re.split(r"[/-]", raw_dob)
            raw_dob = f"{yyyy}-{mm}-{dd}"
        slots["dob"] = raw_dob

    if pin_m := PIN_RE.search(text):
        pin_val = pin_m.group(1)
        if not re.search(rf"\d{pin_val}|{pin_val}\d", text):
            slots["pin_code"] = pin_val

    tds_val: int | None = None
    if m := TDS_AFTER_RE.search(text):
        tds_val = _scale_amount(m.group(1), m.group(2))
    elif m := TDS_BEFORE_RE.search(text):
        tds_val = _scale_amount(m.group(1), m.group(2))
    if tds_val is not None and tds_val >= 0:
        slots["total_tds_deducted"] = tds_val

    gross_val: int | None = None
    if m := GROSS_CONTEXT_RE.search(text):
        gross_val = _scale_amount(m.group(1), m.group(2))
    elif m := LAKH_RE.search(text):
        candidate = _scale_amount(m.group(1), "lakh")
        if candidate != tds_val:
            gross_val = candidate
    elif m := THOUSAND_RE.search(text):
        candidate = _scale_amount(m.group(1), "k")
        if candidate >= 50_000 and candidate != tds_val:
            gross_val = candidate

    if gross_val is not None and gross_val > 0:
        slots["digital_gross_receipts"] = gross_val

    return slots
