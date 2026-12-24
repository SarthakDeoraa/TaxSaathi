"""Warm, natural Indian WhatsApp persona copy (English, Hinglish, Hindi) with strict lock-screen safety."""

from __future__ import annotations

from taxsaathi.fsm.messages import QuickReplyButton
from taxsaathi.fsm.states import FSMState, SubStep


def greeting_copy() -> tuple[str, list[QuickReplyButton]]:
    text = (
        "Namaste! Main hoon TaxSaathi — aapka gig-worker ITR-4 dost.\n"
        "Swiggy, Zomato, Uber ya Ola ka TDS refund wapas paana ab 2 minute ka kaam hai — "
        "bina kisi Aadhaar OTP ya password ke!\n\n"
        "🔒 Kabhi bhi *DELETE MY DATA* likh kar apna data mita sakte hain.\n"
        "Apni pasand ki bhasha chunein:"
    )
    return text, [
        QuickReplyButton("lang_hinglish", "Hinglish"),
        QuickReplyButton("lang_en", "English"),
        QuickReplyButton("lang_hi", "Hindi"),
    ]


def aadhaar_check_copy(lang: str) -> tuple[str, list[QuickReplyButton]]:
    copy = {
        "hinglish": (
            "Quick 60-Second Check (1/2) ✅\n"
            "Kya aapka mobile number Aadhaar se linked hai?\n"
            "Baad mein incometax.gov.in par Aadhaar OTP se return verify karne ke liye yeh kaam aayega."
        ),
        "en": (
            "Quick 60-Second Check (1/2) ✅\n"
            "Is your mobile number linked to your Aadhaar?\n"
            "You'll use it later for Aadhaar OTP e-Verification directly on incometax.gov.in."
        ),
        "hi": (
            "त्वरित 60-सेकंड जांच (1/2) ✅\n"
            "क्या आपका मोबाइल नंबर आधार से लिंक है?\n"
            "बाद में incometax.gov.in पर आधार OTP से वेरिफाई करने के लिए यह ज़रूरी है।"
        ),
    }
    btns = {
        "hinglish": [QuickReplyButton("aadhaar_yes", "Haan, linked hai"), QuickReplyButton("aadhaar_no", "Abhi nahi")],
        "hi": [QuickReplyButton("aadhaar_yes", "हाँ, लिंक है"), QuickReplyButton("aadhaar_no", "अभी नहीं")],
    }.get(lang, [QuickReplyButton("aadhaar_yes", "Yes, linked"), QuickReplyButton("aadhaar_no", "Not linked yet")])
    return copy.get(lang, copy["en"]), btns


def bank_check_copy(lang: str) -> tuple[str, list[QuickReplyButton]]:
    copy = {
        "hinglish": (
            "Quick 60-Second Check (2/2) 🏦\n"
            "Kya aapka apna PAN-matched bank account incometax.gov.in par pre-validated hai?\n"
            "Tip: Family account par refund reject ho jaata hai, aur ₹1 penny-drop mein 1–3 din lagte hain."
        ),
        "en": (
            "Quick 60-Second Check (2/2) 🏦\n"
            "Is your own PAN-matched bank account pre-validated on incometax.gov.in?\n"
            "Tip: Family accounts get rejected, and ₹1 penny-drop validation takes 1–3 days."
        ),
        "hi": (
            "त्वरित 60-सेकंड जांच (2/2) 🏦\n"
            "क्या आपका स्वयं का PAN-लिंक्ड बैंक खाता incometax.gov.in पर pre-validated है?\n"
            "टिप: परिवार का खाता अस्वीकार हो जाता है, और ₹1 वेरिफिकेशन में 1–3 दिन लगते हैं।"
        ),
    }
    btns = {
        "hinglish": [QuickReplyButton("bank_yes", "Haan, ready hai"), QuickReplyButton("bank_no", "Karwa lunga")],
        "hi": [QuickReplyButton("bank_yes", "हाँ, तैयार है"), QuickReplyButton("bank_no", "करवा लूँगा")],
    }.get(lang, [QuickReplyButton("bank_yes", "Yes, pre-validated"), QuickReplyButton("bank_no", "Will validate now")])
    return copy.get(lang, copy["en"]), btns


def consent_copy(lang: str) -> tuple[str, list[QuickReplyButton]]:
    copy = {
        "hinglish": (
            "Zero-OTP Privacy Promise 🔒\n"
            "Hum kabhi bhi aapka Aadhaar OTP ya Income Tax password nahi maangenge. "
            "Hum sirf aapka portal-ready ITR-4 JSON banayenge jo aap khud incometax.gov.in par upload kar sakein.\n\n"
            "Chalein shuru karein?"
        ),
        "en": (
            "Zero-OTP Privacy Promise 🔒\n"
            "TaxSaathi never asks for your Aadhaar OTP or portal password. "
            "We prepare your validated ITR-4 JSON file so you can upload and e-verify safely on incometax.gov.in.\n\n"
            "Ready to get your TDS refund?"
        ),
        "hi": (
            "गोपनीयता का वादा (Zero-OTP) 🔒\n"
            "हम कभी आपका आधार OTP या पासवर्ड नहीं मांगेंगे। हम केवल आपका तैयार ITR-4 JSON बनाएंगे।\n\n"
            "क्या हम शुरू करें?"
        ),
    }
    btns = {
        "hinglish": [QuickReplyButton("consent_yes", "Haan, Shuru Karein"), QuickReplyButton("consent_no", "Baad Mein")],
        "hi": [QuickReplyButton("consent_yes", "हाँ, शुरू करें"), QuickReplyButton("consent_no", "बाद में")],
    }.get(lang, [QuickReplyButton("consent_yes", "I Agree, Start"), QuickReplyButton("consent_no", "Not Now")])
    return copy.get(lang, copy["en"]), btns


def intake_prompt_copy(lang: str) -> tuple[str, list[QuickReplyButton]]:
    copy = {
        "hinglish": (
            "Step 2: Kamai aur TDS ki Jaankari 📄\n"
            "Apna Form 26AS / AIS PDF ya Swiggy/Zomato/Uber payout screenshot bhej dein!\n"
            "Ya seedha likh/bol dein, jaise: *\"Swiggy se saal ka 4 lakh kamaya aur 4000 TDS kata\"* — ya neeche button tap karein:"
        ),
        "en": (
            "Step 2: Earnings & TDS Intake 📄\n"
            "Upload your Form 26AS / AIS PDF or Swiggy/Zomato/Uber payout screenshot!\n"
            "Or just type/send a voice note like *\"Swiggy 4 lakh annual and 4000 TDS\"*, or tap below:"
        ),
        "hi": (
            "चरण 2: कमाई और TDS की जानकारी 📄\n"
            "अपना Form 26AS / AIS PDF या पेआउट स्क्रीनशॉट भेजें — "
            "या सीधे लिखें/वॉइस नोट भेजें, या नीचे बटन दबाएं:"
        ),
    }
    return copy.get(lang, copy["en"]), [
        QuickReplyButton("intake_manual", "Enter Manually"),
        QuickReplyButton("intake_demo_a", "Try Sample (1.8L)"),
        QuickReplyButton("intake_demo_b", "Try Sample (4L)"),
    ]


def stage3_eligibility_copy(
    lang: str,
    gross: int,
    tds: int,
    profit: int,
    tax_payable: int,
    refund_due: int,
    alert_block: str = "",
) -> tuple[str, list[QuickReplyButton]]:
    if lang == "hinglish":
        text = (
            "Step 3: Aapka Refund Estimate 🎉\n"
            f"{alert_block}"
            f"• Digital Kamai: Rs. {gross:,}\n"
            f"• 6% Presumptive Profit (Sec 44AD): Rs. {profit:,}\n"
            f"• Tax Payable: Rs. {tax_payable:,}\n"
            f"• *Poora TDS Refund Milega: Rs. {refund_due:,}* (TDS: Rs. {tds:,})\n\n"
            "Simple ITR-4 (6% rule, bina petrol bill jhanjhat) ke saath aage badhein?"
        )
    elif lang == "hi":
        text = (
            "चरण 3: आपका रिफंड अनुमान 🎉\n"
            f"{alert_block}"
            f"• डिजिटल कमाई: Rs. {gross:,}\n"
            f"• 6% अनुमानित लाभ (धारा 44AD): Rs. {profit:,}\n"
            f"• देय कर: Rs. {tax_payable:,} | *अनुमानित रिफंड: Rs. {refund_due:,}*\n\n"
            "क्या हम सरल ITR-4 (6% नियम) के साथ आगे बढ़ें?"
        )
    else:
        text = (
            "Step 3: Eligibility & Refund Check 🎉\n"
            f"{alert_block}"
            f"• Annual Digital Receipts: Rs. {gross:,}\n"
            f"• 6% Presumptive Profit (Sec 44AD): Rs. {profit:,}\n"
            f"• Tax Payable: Rs. {tax_payable:,} | *Estimated Refund: Rs. {refund_due:,}*\n\n"
            "Go ahead with simple ITR-4 (no expense bills needed), or do you have actual expense books / capital gains?"
        )
    return text, [
        QuickReplyButton("exp_itr4", "Simple ITR-4 (6%)"),
        QuickReplyButton("exp_actual", "Claim Petrol Bills"),
        QuickReplyButton("exp_complex", "Capital Gains / NRI"),
    ]


def out_of_scope_copy(lang: str) -> str:
    return {
        "hinglish": (
            "Haha, main sirf aapke Swiggy/Zomato/Uber ITR-4 tax refund mein expert hoon! 😊 "
            "Is topic par madad nahi kar paunga, par aapka TDS refund zaroor dilwa dunga."
        ),
        "hi": (
            "मैं केवल गिग-वर्कर ITR-4 टैक्स रिफंड में मदद करता हूँ। 😊 "
            "चलिए आपका रिफंड पूरा करते हैं!"
        ),
    }.get(
        lang,
        "I'm specialized only in Indian gig-worker ITR-4 tax refunds (Swiggy/Zomato/Uber/Ola) — let's get your refund done!",
    )


def resume_bridge_copy(state: FSMState, sub_step: SubStep, lang: str) -> str:
    """Warm, context-aware resume bridge appended after TAX_DOUBT or OUT_OF_SCOPE replies."""
    hinglish_map = {
        FSMState.STATE_READINESS_AND_CONSENT: "Wapas Step 1 par: aage badhne ke liye upar ka button tap karein ya 'Haan' likhein.",
        FSMState.STATE_DOCUMENT_OR_CHAT_INTAKE: "Wapas Step 2 par: apna Form 26AS/AIS PDF bhejein, ya seedha apni saal ki kamai aur TDS likh dein!",
        FSMState.STATE_RECONCILE_AND_GUARDRAILS: "Wapas Step 3 par: aage badhne ke liye *Simple ITR-4 (6%)* tap karein.",
        FSMState.STATE_CONFIRM_DETAILS_AND_CALC: "Wapas Step 4 par: apni baaki details (Name/PAN/Bank/Address) bhejein ya *Confirm & Generate* tap karein.",
        FSMState.STATE_GENERATE_JSON_AND_HANDOFF: "Aapka ITR-4 JSON upar ready hai! Koi aur doubt ho toh pooch sakte hain.",
        FSMState.STATE_POST_FILING_REMINDERS: "Wapas Step 6 par: 30-day e-Verify & refund reminder on karna chahenge?",
        FSMState.STATE_ESCALATED_CA_REVIEW: "Aapka case CA review dashboard par queue mein hai. Koi aur tax doubt ho toh pooch lein!",
    }
    en_map = {
        FSMState.STATE_READINESS_AND_CONSENT: "Back to Step 1 (Readiness Check): tap a button above to continue.",
        FSMState.STATE_DOCUMENT_OR_CHAT_INTAKE: "Back to Step 2: send your Form 26AS/AIS PDF, or just type your annual earnings & TDS!",
        FSMState.STATE_RECONCILE_AND_GUARDRAILS: "Back to Step 3: tap *Simple ITR-4 (6%)* to continue.",
        FSMState.STATE_CONFIRM_DETAILS_AND_CALC: "Back to Step 4: send the next detail (Name/PAN/Bank/Address) or tap *Confirm & Generate*.",
        FSMState.STATE_GENERATE_JSON_AND_HANDOFF: "Your ITR-4 JSON handoff is ready above!",
        FSMState.STATE_POST_FILING_REMINDERS: "Back to Step 6: tap above if you'd like 30-day e-Verify & refund reminders.",
        FSMState.STATE_ESCALATED_CA_REVIEW: "Your case is queued on our CA review dashboard — feel free to ask any ITR-4 doubt meanwhile!",
    }
    hi_map = {
        FSMState.STATE_READINESS_AND_CONSENT: "वापस चरण 1 पर: आगे बढ़ने के लिए ऊपर का बटन दबाएं।",
        FSMState.STATE_DOCUMENT_OR_CHAT_INTAKE: "वापस चरण 2 पर: अपना Form 26AS/AIS PDF भेजें या अपनी सालाना कमाई और TDS बताएं।",
        FSMState.STATE_RECONCILE_AND_GUARDRAILS: "वापस चरण 3 पर: आगे बढ़ने के लिए *Simple ITR-4 (6%)* चुनें।",
        FSMState.STATE_CONFIRM_DETAILS_AND_CALC: "वापस चरण 4 पर: मांगी गई जानकारी (नाम/PAN/बैंक/पता) भेजें या कन्फर्म करें।",
        FSMState.STATE_GENERATE_JSON_AND_HANDOFF: "आपका ITR-4 JSON ऊपर तैयार है!",
        FSMState.STATE_POST_FILING_REMINDERS: "वापस चरण 6 पर: क्या आप 30-दिन e-Verify रिमाइंडर चालू करना चाहेंगे?",
        FSMState.STATE_ESCALATED_CA_REVIEW: "आपका केस CA रिव्यू डैशबोर्ड पर भेजा गया है।",
    }
    table = {"hinglish": hinglish_map, "hi": hi_map}.get(lang, en_map)
    return table.get(state, en_map[FSMState.STATE_READINESS_AND_CONSENT])
