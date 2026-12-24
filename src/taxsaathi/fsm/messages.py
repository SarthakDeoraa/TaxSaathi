"""Multilingual (EN / Hinglish / HI) lock-screen-safe copy and Quick Reply button helpers."""

from __future__ import annotations

from dataclasses import dataclass

from taxsaathi.fsm.states import FSMState, SubStep


@dataclass(frozen=True)
class QuickReplyButton:
    id: str
    title: str

    def __post_init__(self) -> None:
        if len(self.title) > 20:
            raise ValueError(f"WhatsApp Quick Reply button title exceeds 20 chars: {self.title!r}")
        if len(self.id) > 256:
            raise ValueError("WhatsApp Quick Reply button ID exceeds 256 chars")


def get_greeting_copy() -> tuple[str, list[QuickReplyButton]]:
    text = (
        "Namaste! Welcome to TaxSaathi.\n"
        "Claim your Swiggy / Zomato / Uber TDS refund with a validated ITR-4 JSON — "
        "zero Aadhaar OTP or password ever asked here.\n\n"
        "Type DELETE MY DATA anytime to erase your session.\n"
        "Choose your language:"
    )
    buttons = [
        QuickReplyButton("lang_en", "English"),
        QuickReplyButton("lang_hinglish", "Hinglish"),
        QuickReplyButton("lang_hi", "Hindi"),
    ]
    return text, buttons


def get_aadhaar_check_copy(lang: str) -> tuple[str, list[QuickReplyButton]]:
    text = {
        "en": (
            "60-Second Readiness Check (1/2)\n"
            "Is your mobile number linked to your Aadhaar?\n"
            "(You'll need this later to complete Aadhaar OTP e-Verification directly on incometax.gov.in.)"
        ),
        "hinglish": (
            "60-Second Readiness Check (1/2)\n"
            "Kya aapka mobile number Aadhaar se linked hai?\n"
            "(Baad mein incometax.gov.in par Aadhaar OTP e-Verify karne ke liye yeh zaroori hai.)"
        ),
        "hi": (
            "60-सेकंड तैयारी जांच (1/2)\n"
            "क्या आपका मोबाइल नंबर आधार से लिंक है?\n"
            "(बाद में incometax.gov.in पर आधार OTP e-Verify करने के लिए यह ज़रूरी है।)"
        ),
    }.get(lang, "60-Second Readiness Check (1/2)\nIs your mobile number linked to your Aadhaar?")
    return text, [
        QuickReplyButton("aadhaar_yes", "Yes, linked"),
        QuickReplyButton("aadhaar_no", "Not linked yet"),
    ]


def get_bank_check_copy(lang: str) -> tuple[str, list[QuickReplyButton]]:
    text = {
        "en": (
            "60-Second Readiness Check (2/2)\n"
            "Is your own PAN-matched bank account pre-validated on incometax.gov.in?\n"
            "Note: Family accounts are rejected, and ₹1 penny-drop pre-validation takes 1–3 days."
        ),
        "hinglish": (
            "60-Second Readiness Check (2/2)\n"
            "Kya aapka khud ka PAN-matched bank account incometax.gov.in par pre-validated hai?\n"
            "Note: Family ka account reject ho jaata hai, aur penny-drop validation mein 1–3 din lagte hain."
        ),
        "hi": (
            "60-सेकंड तैयारी जांच (2/2)\n"
            "क्या आपका स्वयं का PAN-लिंक्ड बैंक खाता incometax.gov.in पर pre-validated है?\n"
            "नोट: परिवार के खाते अस्वीकार हो जाते हैं, और वेरिफिकेशन में 1-3 दिन लगते हैं।"
        ),
    }.get(lang, "60-Second Readiness Check (2/2)\nIs your bank account pre-validated on incometax.gov.in?")
    return text, [
        QuickReplyButton("bank_yes", "Yes, pre-validated"),
        QuickReplyButton("bank_no", "Will validate now"),
    ]


def get_consent_copy(lang: str) -> tuple[str, list[QuickReplyButton]]:
    text = {
        "en": (
            "Privacy & Zero-OTP Consent\n"
            "We will never ask for your Aadhaar OTP or Income Tax portal password. "
            "We only prepare your ITR-4 JSON file for you to upload on incometax.gov.in.\n"
            "Type DELETE MY DATA anytime to wipe your info. Ready to start?"
        ),
        "hinglish": (
            "Privacy & Zero-OTP Consent\n"
            "Hum kabhi aapka Aadhaar OTP ya Income Tax password nahi maangenge. "
            "Hum sirf aapka ITR-4 JSON banayenge jo aap khud incometax.gov.in par upload karenge.\n"
            "Kabhi bhi DELETE MY DATA likh kar data hata sakte hain. Shuru karein?"
        ),
        "hi": (
            "गोपनीयता और सहमति\n"
            "हम कभी भी आपका आधार OTP या पासवर्ड नहीं मांगेंगे। हम केवल आपका ITR-4 JSON बनाएंगे।\n"
            "कभी भी DELETE MY DATA लिखकर डेटा हटा सकते हैं। क्या हम शुरू करें?"
        ),
    }.get(lang, "Privacy & Zero-OTP Consent\nReady to proceed?")
    return text, [
        QuickReplyButton("consent_yes", "I Agree, Start"),
        QuickReplyButton("consent_no", "Not Now"),
    ]


def get_intake_prompt(lang: str) -> tuple[str, list[QuickReplyButton]]:
    text = {
        "en": (
            "Step 2: Earnings & TDS Intake\n"
            "Upload your Form 26AS / AIS PDF or Swiggy/Zomato/Uber payout screenshot — "
            "or tap 'Enter Manually' to answer 3 quick questions (voice notes also work!)."
        ),
        "hinglish": (
            "Step 2: Earnings & TDS Intake\n"
            "Apna Form 26AS / AIS PDF ya Swiggy/Zomato/Uber payout screenshot bhejein — "
            "ya 'Enter Manually' tap karein (voice note bhi bhej sakte hain!)."
        ),
        "hi": (
            "चरण 2: आय और TDS विवरण\n"
            "अपना Form 26AS / AIS PDF या पेआउट स्क्रीनशॉट भेजें — "
            "या 'Enter Manually' चुनें।"
        ),
    }.get(lang, "Step 2: Upload Form 26AS/AIS PDF or tap 'Enter Manually'.")
    return text, [
        QuickReplyButton("intake_manual", "Enter Manually"),
        QuickReplyButton("intake_demo_a", "Try Sample (1.8L)"),
        QuickReplyButton("intake_demo_b", "Try Sample (4L)"),
    ]


def get_resume_prompt(state: FSMState, sub_step: SubStep, lang: str) -> str:
    """Context-aware resume hint appended after a mid-flow TAX_DOUBT or OUT_OF_SCOPE answer."""
    hints_en = {
        FSMState.STATE_READINESS_AND_CONSENT: "Back to Step 1 (Readiness Check): tap a button above to continue.",
        FSMState.STATE_DOCUMENT_OR_CHAT_INTAKE: "Back to Step 2: upload your Form 26AS/AIS PDF, or reply with your annual earnings.",
        FSMState.STATE_RECONCILE_AND_GUARDRAILS: "Back to Step 3: confirm your earnings & eligibility check to continue.",
        FSMState.STATE_CONFIRM_DETAILS_AND_CALC: "Back to Step 4: send the requested PAN/bank/address detail or tap Confirm.",
        FSMState.STATE_GENERATE_JSON_AND_HANDOFF: "Back to Step 5: your ITR-4 JSON handoff is ready above.",
        FSMState.STATE_POST_FILING_REMINDERS: "Back to Step 6: tap if you'd like 30-day e-Verify & refund reminders.",
        FSMState.STATE_ESCALATED_CA_REVIEW: "Your case is queued for CA review on our dashboard. Ask any ITR-4 doubt meanwhile!",
    }
    hints_hinglish = {
        FSMState.STATE_READINESS_AND_CONSENT: "Wapas Step 1 par: aage badhne ke liye upar ka button tap karein.",
        FSMState.STATE_DOCUMENT_OR_CHAT_INTAKE: "Wapas Step 2 par: apna Form 26AS/AIS PDF bhejein ya annual earnings batayein.",
        FSMState.STATE_RECONCILE_AND_GUARDRAILS: "Wapas Step 3 par: apna eligibility check confirm karein.",
        FSMState.STATE_CONFIRM_DETAILS_AND_CALC: "Wapas Step 4 par: maangi gayi PAN/bank/address detail bhejein ya Confirm tap karein.",
        FSMState.STATE_GENERATE_JSON_AND_HANDOFF: "Wapas Step 5 par: aapka ITR-4 JSON upar ready hai.",
        FSMState.STATE_POST_FILING_REMINDERS: "Wapas Step 6 par: 30-day e-Verify & refund reminders ke liye tap karein.",
        FSMState.STATE_ESCALATED_CA_REVIEW: "Aapka case CA review dashboard par queue mein hai.",
    }
    table = hints_hinglish if lang == "hinglish" else hints_en
    return table.get(state, "Continue where you left off.")
