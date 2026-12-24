"""Pre-FSM Intent Router classifying incoming messages without mutating conversation state."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from taxsaathi.ai.llm_client import LLMClient


class MessageIntent(StrEnum):
    FLOW_INPUT = "FLOW_INPUT"
    TAX_DOUBT = "TAX_DOUBT"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    DELETE_DATA = "DELETE_DATA"


@dataclass(frozen=True)
class IntentClassification:
    intent: MessageIntent
    confidence: float
    reason: str


DELETE_PATTERNS = (
    "delete my data",
    "wipe my data",
    "erase my data",
    "mera data delete",
    "data hatao",
)

TAX_DOUBT_KEYWORDS = (
    "tds", "20%", "1%", "194c", "194o", "194-o", "206aa", "gst", "20 lakh", "petrol",
    "fuel", "servicing", "insurance", "itr-3", "itr3", "itr-1", "itr1", "itr-u", "itru",
    "condonation", "e-verify", "everify", "30 days", "refund time", "kab aayega",
    "kyun kaata", "kyu kata", "why did", "how long", "do i need", "can i deduct",
    "form 16", "penny drop", "pre-validate", "119(2)(b)", "previous year", "old refund",
    "pichle saal", "helpline", "kitne din",
)

OUT_OF_SCOPE_KEYWORDS = (
    "crypto", "bitcoin", "cricket", "weather", "ipl", "stock tip", "movie", "recipe",
    "joke", "politics", "news", "visa", "passport",
)

QUESTION_STARTERS = re.compile(
    r"^(why|how|what|when|can i|do i|is |are |should i|kya |kyun |kyu |kaise |kitna |kab )",
    re.IGNORECASE,
)


class IntentRouter:
    """Routes every incoming message to FLOW_INPUT, TAX_DOUBT, OUT_OF_SCOPE, or DELETE_DATA."""

    def __init__(self, llm_client: LLMClient | None = None) -> None:
        self.llm_client = llm_client

    def classify(
        self,
        text: str,
        current_state: str,
        is_button_reply: bool = False,
        has_media: bool = False,
    ) -> IntentClassification:
        cleaned = (text or "").strip()
        lowered = cleaned.lower()

        # 1. Explicit privacy wipe command always takes top priority
        if any(pat in lowered for pat in DELETE_PATTERNS):
            return IntentClassification(MessageIntent.DELETE_DATA, 1.0, "Explicit user data deletion request")

        # 2. Tap-only Quick Reply buttons and uploaded PDFs/images are always flow inputs
        if is_button_reply or has_media:
            return IntentClassification(MessageIntent.FLOW_INPUT, 1.0, "Interactive button or document upload")

        if not cleaned:
            return IntentClassification(MessageIntent.FLOW_INPUT, 0.8, "Empty text payload")

        # 3. High-signal deterministic tax doubt check (fast path, saves latency/quota)
        is_question = "?" in cleaned or bool(QUESTION_STARTERS.match(cleaned))
        has_tax_kw = any(kw in lowered for kw in TAX_DOUBT_KEYWORDS)
        has_oos_kw = any(kw in lowered for kw in OUT_OF_SCOPE_KEYWORDS)

        if has_oos_kw and not has_tax_kw:
            return IntentClassification(MessageIntent.OUT_OF_SCOPE, 0.9, "Non-tax out-of-scope topic")

        if has_tax_kw and (is_question or len(cleaned.split()) >= 4):
            return IntentClassification(MessageIntent.TAX_DOUBT, 0.92, "Tax question detected via domain cues")

        # 4. LLM classification when live provider is configured and input is ambiguous
        if self.llm_client is not None and self.llm_client.has_live_provider:
            system_prompt = (
                "You are an intent classifier for TaxSaathi, an Indian gig-worker WhatsApp ITR-4 bot.\n"
                f"Current FSM state: {current_state}\n"
                "Classify the user's message into exactly one intent:\n"
                "- FLOW_INPUT: answering the bot's prompt, providing PAN/name/bank/income/address/yes/no.\n"
                "- TAX_DOUBT: asking a question or expressing confusion about Indian taxes, TDS, GST, ITR-4/ITR-3, refunds, or e-verify.\n"
                "- OUT_OF_SCOPE: unrelated chatter (cricket, weather, jokes, crypto trading tips, etc.).\n"
                "- DELETE_DATA: asking to delete/wipe their data.\n"
                'Return JSON: {"intent": "...", "confidence": 0.0-1.0, "reason": "..."}'
            )
            result = self.llm_client.generate_json(system_prompt=system_prompt, user_prompt=cleaned)
            if result and result.get("intent") in {m.value for m in MessageIntent}:
                return IntentClassification(
                    intent=MessageIntent(result["intent"]),
                    confidence=float(result.get("confidence", 0.8)),
                    reason=str(result.get("reason", "LLM classification")),
                )

        # 5. Offline heuristic fallback
        if is_question and len(cleaned.split()) >= 3:
            return IntentClassification(MessageIntent.TAX_DOUBT, 0.65, "General question heuristic")

        return IntentClassification(MessageIntent.FLOW_INPUT, 0.85, "Default flow input")
