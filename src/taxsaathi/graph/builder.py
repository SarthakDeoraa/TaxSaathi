"""LangGraph Neuro-Symbolic StateGraph: Conversational Gemini Brain + Deterministic Tax Tools + Offline Fallback."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections import OrderedDict
from datetime import date
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from taxsaathi.ai.audio_transcriber import AudioTranscriber
from taxsaathi.ai.document_extractor import DocumentExtractor
from taxsaathi.ai.intent_router import DELETE_PATTERNS, IntentRouter, MessageIntent
from taxsaathi.ai.llm_client import LLMClient
from taxsaathi.config import Settings, get_settings
from taxsaathi.core.calculator import TaxCalculator
from taxsaathi.core.guardrails import GuardrailEvaluator
from taxsaathi.core.models import (
    AddressInfo,
    AssessmentYear,
    BankAccountInfo,
    BusinessNatureCode,
    ITR4FilingInput,
    PersonalDetails,
    TaxComputationInput,
    TaxpayerProfileFlags,
    TDSEntry,
)
from taxsaathi.core.tds_classifier import TDSClassifier
from taxsaathi.db.database import Database
from taxsaathi.db.models import AuditLog, EscalationCase, ExportRecord, ReminderOptIn, UserSession
from taxsaathi.eri.gateway import ERIGateway, ERIResult, get_eri_gateway
from taxsaathi.fsm.messages import QuickReplyButton
from taxsaathi.fsm.states import FSMState, SubStep
from taxsaathi.graph.persona import (
    aadhaar_check_copy,
    bank_check_copy,
    consent_copy,
    greeting_copy,
    intake_prompt_copy,
    out_of_scope_copy,
    resume_bridge_copy,
    stage3_eligibility_copy,
)
from taxsaathi.graph.prompts import (
    DATE_RE,
    IFSC_RE,
    PAN_RE,
    PIN_RE,
    build_brain_system_prompt,
    extract_slots_regex,
)
from taxsaathi.graph.state import EphemeralMediaStore, TaxSaathiState
from taxsaathi.graph.tools import (
    TOOL_DECLARATIONS,
    DeterministicToolExecutor,
    compute_missing_fields,
    derive_fsm_stage,
    resolve_state_code,
    sync_tds_entries,
)
from taxsaathi.rag.retriever import TaxKnowledgeRAG
from taxsaathi.transport.privacy import hash_phone, mask_pan, mask_phone, sanitize_for_lockscreen

NUMBER_RE = re.compile(r"([0-9][0-9,]*)")
GREETING_WORDS = {"hi", "hello", "hey", "namaste", "hii", "hiii", "start", "menu"}
MAX_HISTORY_TURNS = 16
MAX_TOOL_HOPS = 3

BUTTON_TO_NATURAL_TEXT = {
    "lang_hinglish": "Let's talk in Hinglish please.",
    "lang_en": "Let's talk in English please.",
    "lang_hi": "कृपया हिंदी में बात करें।",
    "aadhaar_yes": "Yes, my mobile number is linked to my Aadhaar.",
    "aadhaar_no": "No, my mobile number is not linked to Aadhaar yet.",
    "bank_yes": "Yes, my own PAN-matched bank account is pre-validated on incometax.gov.in.",
    "bank_no": "Not yet, I will pre-validate my bank account on incometax.gov.in.",
    "consent_yes": "I agree to proceed with zero-OTP ITR-4 JSON generation.",
    "consent_no": "Not right now, maybe later.",
    "intake_manual": "I want to tell you my earnings and TDS manually.",
    "intake_demo_a": "Let's try the sample Swiggy rider profile: Rs 1,80,000 annual digital earnings and Rs 1,800 TDS.",
    "intake_demo_b": "Let's try the sample Zomato rider profile: Rs 4,00,000 annual digital earnings and Rs 4,000 TDS.",
    "plat_delivery": "I work on Swiggy / Zomato delivery.",
    "plat_ride": "I drive for Uber / Ola.",
    "plat_other": "I work on another gig platform.",
    "exp_itr4": "Let's go with simple ITR-4 presumptive (6%).",
    "exp_actual": "I want to check if I should claim actual petrol and bike servicing bills.",
    "exp_complex": "I have capital gains / foreign assets / NRI status.",
    "confirm_generate": "Yes, everything looks right! Please generate my ITR-4 JSON and handoff guide now.",
    "confirm_restart": "I want to edit my details before generating.",
    "remind_yes": "Yes, please activate the 30-day e-Verify and refund WhatsApp reminders!",
    "remind_no": "No thanks, I don't need reminders right now.",
}


def _serialize_buttons(buttons: list[QuickReplyButton]) -> list[dict[str, str]]:
    return [{"id": b.id, "title": b.title} for b in buttons]


class TaxSaathiGraphRunner:
    """Compiles and runs the TaxSaathi LangGraph StateGraph with WAL SqliteSaver."""

    def __init__(
        self,
        db: Database,
        settings: Settings | None = None,
        rag: TaxKnowledgeRAG | None = None,
        intent_router: IntentRouter | None = None,
        document_extractor: DocumentExtractor | None = None,
        audio_transcriber: AudioTranscriber | None = None,
        eri_gateway: ERIGateway | None = None,
        llm_client: LLMClient | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.db = db
        self.llm_client = llm_client or LLMClient(settings=self.settings)
        self.rag = rag or TaxKnowledgeRAG(settings=self.settings, llm_client=self.llm_client)
        self.intent_router = intent_router or IntentRouter(llm_client=None)
        self.document_extractor = document_extractor or DocumentExtractor(settings=self.settings)
        self.audio_transcriber = audio_transcriber or AudioTranscriber(settings=self.settings)
        self.eri_gateway = eri_gateway or get_eri_gateway(settings=self.settings)
        self.tool_executor = DeterministicToolExecutor(db=self.db, rag=self.rag, eri_gateway=self.eri_gateway)
        self.media_store = EphemeralMediaStore()
        self._locks_guard = threading.Lock()
        self._phone_locks: OrderedDict[str, threading.Lock] = OrderedDict()

        ckpt_path = self.settings.checkpoint_db_path
        if ckpt_path != ":memory:":
            Path(ckpt_path).parent.mkdir(parents=True, exist_ok=True)
        self._ckpt_conn = sqlite3.connect(ckpt_path, check_same_thread=False)
        if ckpt_path != ":memory:":
            self._ckpt_conn.execute("PRAGMA journal_mode=WAL;")
            self._ckpt_conn.execute("PRAGMA synchronous=NORMAL;")
            self._ckpt_conn.execute("PRAGMA busy_timeout=5000;")
        self.checkpointer = SqliteSaver(self._ckpt_conn)
        self.checkpointer.setup()

        self.graph = self._build_graph()

    def close(self) -> None:
        try:
            self._ckpt_conn.close()
        except Exception:
            pass

    def get_mermaid_diagram(self) -> str:
        return self.graph.get_graph().draw_mermaid()

    def _build_graph(self):
        workflow = StateGraph(TaxSaathiState)

        workflow.add_node("entry_preprocess", self._entry_preprocess)
        workflow.add_node("delete_data_node", self._delete_data_node)

        # Live Gemini Conversational Brain <-> Deterministic Tool Loop
        workflow.add_node("gemini_brain_node", self._gemini_brain_node)
        workflow.add_node("deterministic_tools_node", self._deterministic_tools_node)

        # Offline deterministic fallback nodes (zero API keys / CI / fallback)
        workflow.add_node("offline_router_node", self._offline_router_node)
        workflow.add_node("rag_doubt_node", self._rag_doubt_node)
        workflow.add_node("out_of_scope_node", self._out_of_scope_node)
        workflow.add_node("flow_and_tax_node", self._flow_and_tax_node)

        workflow.add_node("persona_and_privacy_node", self._persona_and_privacy_node)

        workflow.add_edge(START, "entry_preprocess")
        workflow.add_conditional_edges(
            "entry_preprocess",
            self._route_after_entry,
            {
                "delete": "delete_data_node",
                "brain": "gemini_brain_node",
                "offline": "offline_router_node",
            },
        )

        workflow.add_conditional_edges(
            "gemini_brain_node",
            self._route_after_brain,
            {
                "tool_calls": "deterministic_tools_node",
                "final_reply": "persona_and_privacy_node",
                "fallback_offline": "offline_router_node",
            },
        )
        workflow.add_edge("deterministic_tools_node", "gemini_brain_node")

        workflow.add_conditional_edges(
            "offline_router_node",
            self._route_by_intent,
            {
                MessageIntent.DELETE_DATA.value: "delete_data_node",
                MessageIntent.TAX_DOUBT.value: "rag_doubt_node",
                MessageIntent.OUT_OF_SCOPE.value: "out_of_scope_node",
                MessageIntent.FLOW_INPUT.value: "flow_and_tax_node",
            },
        )

        workflow.add_edge("delete_data_node", "persona_and_privacy_node")
        workflow.add_edge("rag_doubt_node", "persona_and_privacy_node")
        workflow.add_edge("out_of_scope_node", "persona_and_privacy_node")
        workflow.add_edge("flow_and_tax_node", "persona_and_privacy_node")
        workflow.add_edge("persona_and_privacy_node", END)

        return workflow.compile(checkpointer=self.checkpointer)

    def _get_phone_lock(self, phone: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._phone_locks.get(phone)
            if lock is None:
                if len(self._phone_locks) >= 1024:
                    # Evict oldest unlocked entry
                    for k, v in list(self._phone_locks.items()):
                        if not v.locked():
                            self._phone_locks.pop(k, None)
                            break
                lock = threading.Lock()
                self._phone_locks[phone] = lock
            else:
                self._phone_locks.move_to_end(phone)
            return lock

    def invoke_turn(
        self,
        phone_number: str,
        text: str = "",
        button_id: str | None = None,
        media_bytes: bytes | None = None,
        media_mime_type: str | None = None,
        media_filename: str | None = None,
        request_base_url: str | None = None,
    ) -> dict[str, Any]:
        """Run one conversational turn for a rider thread_id (serialized per phone) and handle DELETE cleanup."""
        phone = re.sub(r"\D", "", phone_number) or phone_number.strip()
        phone_lock = self._get_phone_lock(phone)

        with phone_lock:
            media_ref_id = None
            if media_bytes and media_mime_type:
                media_ref_id = self.media_store.put(media_bytes, media_mime_type, media_filename)

            brain_run_id = self.media_store.create_scratchpad()
            llm_calls_before = self.llm_client.total_calls
            turn_input: TaxSaathiState = {
                "phone_number": phone,
                "incoming_text": (text or "").strip(),
                "button_id": button_id,
                "media_ref_id": media_ref_id,
                "brain_run_id": brain_run_id,
                "request_base_url": request_base_url,
                "has_doc_media": False,
                "extracted_doc": None,
                "intent": MessageIntent.FLOW_INPUT.value,
                "extracted_slots": {},
                "brain_next_action": "final_reply",
                "llm_calls_this_turn": 0,
                "reply_text": "",
                "reply_buttons": [],
                "document_url": None,
                "document_filename": None,
                "json_download_url": None,
                "pdf_download_url": None,
                "reply_metadata": {},
            }

            config = {"configurable": {"thread_id": phone}}
            try:
                result: dict[str, Any] = self.graph.invoke(turn_input, config=config)
            finally:
                self.media_store.pop_scratchpad(brain_run_id)

            llm_calls_delta = self.llm_client.total_calls - llm_calls_before
            metadata = dict(result.get("reply_metadata") or {})
            metadata["llm_calls_this_turn"] = llm_calls_delta
            metadata["orchestrator"] = "langgraph"
            metadata["mode"] = "gemini_brain" if self.llm_client.has_live_provider else "offline_deterministic"
            result["reply_metadata"] = metadata

            if result.get("intent") == MessageIntent.DELETE_DATA.value:
                self.checkpointer.delete_thread(phone)

            return result

    # ------------------------------------------------------------------
    # Entry & Routing
    # ------------------------------------------------------------------

    def _entry_preprocess(self, state: TaxSaathiState) -> dict[str, Any]:
        updates: dict[str, Any] = {}
        if not state.get("is_initialized"):
            updates.update(
                {
                    "is_initialized": False,
                    "fsm_state": FSMState.STATE_READINESS_AND_CONSENT.value,
                    "sub_step": SubStep.GREET_LANGUAGE.value,
                    "language": "hinglish",
                    "consent_given": False,
                    "collected_data": {},
                    "messages": [],
                }
            )

        phone = state["phone_number"]
        existing_data = dict(state.get("collected_data") or {})
        media = self.media_store.pop(state.get("media_ref_id"))
        updates["media_ref_id"] = None

        text = (state.get("incoming_text") or "").strip()

        # Hard deterministic privacy wipe check before any media/AI runs
        if any(pat in text.lower() for pat in DELETE_PATTERNS):
            self.media_store.pop_pending_pdf(phone)
            updates["intent"] = MessageIntent.DELETE_DATA.value
            return updates

        if media is not None:
            if media.mime_type.startswith("audio/"):
                transcript = self.audio_transcriber.transcribe(
                    media.data,
                    filename=media.filename or "voice.ogg",
                    mime_type=media.mime_type,
                )
                if transcript:
                    text = transcript
                    updates["incoming_text"] = transcript
            else:
                extracted = self.document_extractor.extract(
                    media.data,
                    media.mime_type,
                    filename=media.filename or "upload.pdf",
                    known_pan=existing_data.get("pan"),
                    known_dob=existing_data.get("dob"),
                )
                if extracted.needs_password:
                    self.media_store.put_pending_pdf(phone, media)
                updates["has_doc_media"] = True
                updates["extracted_doc"] = extracted.model_dump(mode="json")
        elif text and self.media_store.has_pending_pdf(phone):
            # Only treat concise non-question replies as a PDF password attempt; escape loop otherwise
            looks_like_password = ("?" not in text) and (len(text.split()) <= 3)
            pending = self.media_store.pop_pending_pdf(phone)
            if pending is not None and looks_like_password:
                pw_token = text.strip().split()[-1]
                extracted = self.document_extractor.extract(
                    pending.data,
                    pending.mime_type,
                    filename=pending.filename or "upload.pdf",
                    password=pw_token,
                    known_pan=existing_data.get("pan"),
                    known_dob=existing_data.get("dob"),
                )
                if extracted.needs_password:
                    pending.attempts += 1
                    if pending.attempts < 2:
                        self.media_store.put_pending_pdf(phone, pending)
                updates["has_doc_media"] = True
                updates["extracted_doc"] = extracted.model_dump(mode="json")

        return updates

    def _route_after_entry(self, state: TaxSaathiState) -> str:
        if state.get("intent") == MessageIntent.DELETE_DATA.value:
            return "delete"
        if self.llm_client.has_live_provider:
            return "brain"
        return "offline"

    # ------------------------------------------------------------------
    # Live Conversational Gemini Brain <-> Deterministic Tool Loop
    # ------------------------------------------------------------------

    def _gemini_brain_node(self, state: TaxSaathiState) -> dict[str, Any]:
        """Real conversational Gemini brain with full persisted message history and native tool calling."""
        scratchpad = self.media_store.get_scratchpad(state.get("brain_run_id"))
        if scratchpad is None:
            return {"brain_next_action": "fallback_offline"}

        data = dict(state.get("collected_data") or {})
        fsm_state = state.get("fsm_state", FSMState.STATE_READINESS_AND_CONSENT.value)
        missing = compute_missing_fields(data)
        extracted_doc = state.get("extracted_doc")

        system_prompt = build_brain_system_prompt(
            profile=data,
            fsm_state=fsm_state,
            missing_fields=missing,
            extracted_doc=extracted_doc if scratchpad.hop_count == 0 else None,
        )

        # Build initial multi-turn Gemini Contents on hop 0 from persisted 16-turn history
        if scratchpad.hop_count == 0:
            from google.genai import types

            contents: list[Any] = []
            for m in (state.get("messages") or [])[-MAX_HISTORY_TURNS:]:
                role = "user" if m.get("role") == "user" else "model"
                contents.append(types.Content(role=role, parts=[types.Part.from_text(text=m.get("text", ""))]))

            user_text = (state.get("incoming_text") or "").strip()
            btn = (state.get("button_id") or "").strip().lower()
            if btn and btn in BUTTON_TO_NATURAL_TEXT:
                user_text = BUTTON_TO_NATURAL_TEXT[btn]
            elif not user_text and extracted_doc:
                user_text = "I just uploaded my Form 26AS / payout document."
            elif not user_text:
                user_text = "Hi"

            contents.append(types.Content(role="user", parts=[types.Part.from_text(text=user_text)]))
            scratchpad.contents = contents

        # Stop tool-calling if max hops reached so we always produce a crisp final answer
        active_tools = TOOL_DECLARATIONS if scratchpad.hop_count < MAX_TOOL_HOPS else []
        turn_result = self.llm_client.call_brain_with_tools(
            system_prompt=system_prompt,
            contents=scratchpad.contents,
            tool_declarations=active_tools,
            temperature=0.2,
            max_output_tokens=320,
        )

        if turn_result is None:
            return {"brain_next_action": "fallback_offline"}

        if turn_result.tool_calls and scratchpad.hop_count < MAX_TOOL_HOPS:
            if turn_result.model_content is not None:
                scratchpad.contents.append(turn_result.model_content)
            scratchpad.pending_tool_calls = turn_result.tool_calls
            scratchpad.hop_count += 1
            return {"brain_next_action": "tool_calls"}

        # Final natural human reply!
        final_text = (turn_result.text or "").strip()
        if not final_text:
            return {"brain_next_action": "fallback_offline"}

        # Deterministically append exact signed URLs + 5-step handoff when ITR-4 JSON was just generated
        # (prevents LLM token truncation or typos in cryptographic URLs)
        if "generate_itr4_json_and_handoff" in scratchpad.tools_used and state.get("json_download_url"):
            json_url = state["json_download_url"]
            pdf_url = state.get("pdf_download_url", "")
            handoff_block = (
                "\n\n*Download Your Files:*\n"
                f"• *ITR-4 JSON:* {json_url}\n"
                + (f"• *5-Step Handoff PDF:* {pdf_url}\n" if pdf_url else "")
                + "\n*5-Step Upload on incometax.gov.in (Zero OTP here):*\n"
                "1. Log in at https://www.incometax.gov.in\n"
                "2. Go to *e-File -> Income Tax Returns -> File ITR* (AY 2026-27)\n"
                "3. Choose *Offline*, Section *139(1) Original*, Form *ITR-4*\n"
                "4. Upload the downloaded `.json` file\n"
                "5. Complete *Aadhaar OTP e-Verification* within 30 days"
            )
            if json_url not in final_text:
                final_text = f"{final_text}{handoff_block}"

        # Determine contextual Quick Reply buttons (helpful nudges, never a rigid quiz!)
        buttons = self._suggest_contextual_buttons(state, data, scratchpad.tools_used)
        intent_label = (
            MessageIntent.TAX_DOUBT.value
            if "search_tax_knowledge_base" in scratchpad.tools_used and "update_filing_profile" not in scratchpad.tools_used
            else MessageIntent.FLOW_INPUT.value
        )

        # Mirror live state into SQLAlchemy UserSession for /dashboard
        new_fsm_state, new_sub_step = derive_fsm_stage(data, fsm_state)
        self._sync_dashboard_session(
            phone=state["phone_number"],
            fsm_state=new_fsm_state,
            sub_step=new_sub_step,
            language=state.get("language", "hinglish"),
            consent_given=bool(data.get("consent_given", state.get("consent_given", False))),
            data=data,
            state_before=fsm_state,
        )

        meta = dict(state.get("reply_metadata") or {})
        meta["tools_used"] = list(scratchpad.tools_used)

        return {
            "is_initialized": True,
            "fsm_state": new_fsm_state,
            "sub_step": new_sub_step,
            "intent": intent_label,
            "brain_next_action": "final_reply",
            "reply_text": final_text,
            "reply_buttons": _serialize_buttons(buttons),
            "reply_metadata": meta,
        }

    def _deterministic_tools_node(self, state: TaxSaathiState) -> dict[str, Any]:
        """Execute deterministic Python tools requested by Gemini Brain and feed exact results back."""
        from google.genai import types

        scratchpad = self.media_store.get_scratchpad(state.get("brain_run_id"))
        if scratchpad is None:
            return {}

        phone = state["phone_number"]
        data = dict(state.get("collected_data") or {})
        lang = state.get("language", "hinglish")
        fsm_state = state.get("fsm_state", FSMState.STATE_READINESS_AND_CONSENT.value)
        consent_given = bool(state.get("consent_given", False))
        request_base_url = state.get("request_base_url")
        meta = dict(state.get("reply_metadata") or {})

        updates: dict[str, Any] = {}
        response_parts: list[Any] = []

        for call in scratchpad.pending_tool_calls:
            t_name = call["name"]
            t_args = call.get("args") or {}
            scratchpad.tools_used.append(t_name)

            tool_resp, effects = self.tool_executor.execute(
                t_name,
                t_args,
                phone=phone,
                data=data,
                language=lang,
                request_base_url=request_base_url,
            )

            if "language" in effects:
                lang = effects["language"]
            if "consent_given" in effects:
                consent_given = effects["consent_given"]
            if "force_fsm_state" in effects:
                fsm_state = effects["force_fsm_state"]
            if "rag_sources" in effects:
                meta["rag_sources"] = effects["rag_sources"]
                meta["rag_confidence"] = effects.get("rag_confidence", 0.0)
            for url_key in ("document_url", "document_filename", "json_download_url", "pdf_download_url"):
                if effects.get(url_key):
                    updates[url_key] = effects[url_key]
            for meta_key in ("eri_mode", "acknowledgement_no", "refund_due"):
                if meta_key in effects and effects[meta_key] is not None:
                    meta[meta_key] = effects[meta_key]

            response_parts.append(types.Part.from_function_response(name=t_name, response=tool_resp))

        scratchpad.pending_tool_calls = []
        if response_parts:
            scratchpad.contents.append(types.Content(role="user", parts=response_parts))

        new_fsm_state, new_sub_step = derive_fsm_stage(data, fsm_state)
        updates.update(
            {
                "is_initialized": True,
                "fsm_state": new_fsm_state,
                "sub_step": new_sub_step,
                "language": lang,
                "consent_given": consent_given,
                "collected_data": data,
                "reply_metadata": meta,
            }
        )
        return updates

    @staticmethod
    def _route_after_brain(state: TaxSaathiState) -> str:
        return state.get("brain_next_action", "final_reply")

    @staticmethod
    def _suggest_contextual_buttons(
        state: TaxSaathiState,
        data: dict[str, Any],
        tools_used: list[str],
    ) -> list[QuickReplyButton]:
        """Offer optional, helpful Quick Reply buttons at key moments without trapping the rider."""
        if "generate_itr4_json_and_handoff" in tools_used and data.get("json_generated"):
            return [
                QuickReplyButton("remind_yes", "Yes, Remind Me"),
                QuickReplyButton("remind_no", "No Thanks"),
            ]
        if not data.get("json_generated") and len(compute_missing_fields(data)) == 0:
            return [
                QuickReplyButton("confirm_generate", "Confirm & Generate"),
                QuickReplyButton("confirm_restart", "Edit Details"),
            ]
        if not state.get("is_initialized") and not data.get("digital_gross_receipts"):
            return [
                QuickReplyButton("intake_demo_b", "Try Sample (4L)"),
                QuickReplyButton("intake_demo_a", "Try Sample (1.8L)"),
            ]
        return []

    # ------------------------------------------------------------------
    # Offline Deterministic Fallback Path (Zero API Key / CI Tests)
    # ------------------------------------------------------------------

    def _offline_router_node(self, state: TaxSaathiState) -> dict[str, Any]:
        text = (state.get("incoming_text") or "").strip()
        button_id = state.get("button_id")
        has_doc = bool(state.get("has_doc_media"))
        fsm_state = state.get("fsm_state", FSMState.STATE_READINESS_AND_CONSENT.value)

        fast_cls = self.intent_router.classify(
            text=text or (button_id or ""),
            current_state=fsm_state,
            is_button_reply=bool(button_id),
            has_media=has_doc,
        )
        if fast_cls.intent == MessageIntent.DELETE_DATA:
            return {"intent": MessageIntent.DELETE_DATA.value, "extracted_slots": {}}
        if button_id or has_doc:
            return {"intent": MessageIntent.FLOW_INPUT.value, "extracted_slots": {}}

        low = text.lower()
        if not text or low in GREETING_WORDS:
            return {"intent": MessageIntent.FLOW_INPUT.value, "extracted_slots": {}}

        regex_slots = extract_slots_regex(text)
        if fast_cls.intent == MessageIntent.OUT_OF_SCOPE and fast_cls.confidence >= 0.85:
            return {"intent": MessageIntent.OUT_OF_SCOPE.value, "extracted_slots": {}}
        if fast_cls.intent == MessageIntent.TAX_DOUBT and fast_cls.confidence >= 0.90 and not regex_slots:
            return {"intent": MessageIntent.TAX_DOUBT.value, "extracted_slots": {}}

        is_pure_number = bool(re.fullmatch(r"[₹rs.\s0-9,]+", low))
        is_comma_form = "," in text and fsm_state == FSMState.STATE_CONFIRM_DETAILS_AND_CALC.value
        is_yes_no = low in {"yes", "no", "y", "n", "haan", "ha", "nahi", "english", "hinglish", "hindi"}
        has_complete_regex_intake = "digital_gross_receipts" in regex_slots and "total_tds_deducted" in regex_slots
        if is_pure_number or is_comma_form or is_yes_no or has_complete_regex_intake:
            return {"intent": MessageIntent.FLOW_INPUT.value, "extracted_slots": regex_slots}

        return {"intent": fast_cls.intent.value, "extracted_slots": regex_slots}

    @staticmethod
    def _route_by_intent(state: TaxSaathiState) -> str:
        return state.get("intent", MessageIntent.FLOW_INPUT.value)

    def _delete_data_node(self, state: TaxSaathiState) -> dict[str, Any]:
        phone = state["phone_number"]
        p_hash = hash_phone(phone)
        lang = state.get("language", "en")
        data = dict(state.get("collected_data") or {})

        for path_key in ("json_file_path", "pdf_file_path"):
            p = data.get(path_key)
            if p and Path(p).exists():
                Path(p).unlink(missing_ok=True)

        with self.db.session() as db_sess:
            # Unlink ALL export files ever generated by this rider and remove their ExportRecord rows
            exports = db_sess.query(ExportRecord).filter(ExportRecord.phone_hash == p_hash).all()
            for exp in exports:
                for fp in (exp.json_path, exp.pdf_path):
                    if fp and Path(fp).exists():
                        Path(fp).unlink(missing_ok=True)
                db_sess.delete(exp)

            db_sess.query(EscalationCase).filter(EscalationCase.phone_hash == p_hash).delete()
            db_sess.query(ReminderOptIn).filter(ReminderOptIn.phone_number == phone).delete()
            existing = db_sess.get(UserSession, phone)
            if existing:
                db_sess.delete(existing)
            db_sess.add(
                AuditLog(
                    phone_hash=p_hash,
                    event_type="DATA_DELETED",
                    state_before=state.get("fsm_state", ""),
                    state_after="DELETED",
                    intent=MessageIntent.DELETE_DATA.value,
                )
            )

        msg = {
            "hinglish": (
                "Aapka TaxSaathi data, session aur temporary files permanently delete ho gaye hain. 🔒\n"
                "Nayi shuruat ke liye kabhi bhi *Hi* bhejein!"
            ),
            "hi": (
                "आपका TaxSaathi डेटा, सेशन और फाइलें स्थायी रूप से हटा दी गई हैं। 🔒\n"
                "फिर से शुरू करने के लिए कभी भी *Hi* भेजें!"
            ),
        }.get(
            lang,
            "Your TaxSaathi session, personal details, and temporary export files have been permanently deleted. 🔒\n"
            "Send 'Hi' anytime to start fresh.",
        )
        return {
            "fsm_state": "DELETED",
            "sub_step": "DELETED",
            "collected_data": {},
            "messages": [],
            "reply_text": msg,
            "reply_buttons": [],
        }

    def _rag_doubt_node(self, state: TaxSaathiState) -> dict[str, Any]:
        phone = state["phone_number"]
        lang = state.get("language", "en")
        question = state.get("incoming_text", "")
        fsm_state = FSMState(state.get("fsm_state", FSMState.STATE_READINESS_AND_CONSENT.value))
        sub_step = SubStep(state.get("sub_step", SubStep.GREET_LANGUAGE.value))
        history = state.get("messages") or []

        rag_ans = self.rag.answer_doubt(question, language=lang, recent_history=history)

        with self.db.session() as db_sess:
            if rag_ans.escalate_to_ca:
                db_sess.add(
                    EscalationCase(
                        phone_hash=hash_phone(phone),
                        phone_masked=mask_phone(phone),
                        case_type="TAX_DOUBT",
                        summary=f"Unanswered doubt: {question[:180]}",
                        payload_json=json.dumps(
                            {"question": question, "state": fsm_state.value, "confidence": rag_ans.confidence}
                        ),
                    )
                )
            db_sess.add(
                AuditLog(
                    phone_hash=hash_phone(phone),
                    event_type="TAX_DOUBT_RESOLVED" if rag_ans.answered else "TAX_DOUBT_ESCALATED",
                    state_before=fsm_state.value,
                    state_after=fsm_state.value,
                    intent=MessageIntent.TAX_DOUBT.value,
                    details_json=json.dumps({"sources": rag_ans.sources, "confidence": rag_ans.confidence}),
                )
            )

        bridge = resume_bridge_copy(fsm_state, sub_step, lang)
        return {
            "reply_text": f"{rag_ans.answer_text}\n\n---\n{bridge}",
            "reply_buttons": [],
            "reply_metadata": {"rag_sources": rag_ans.sources, "rag_confidence": rag_ans.confidence},
        }

    def _out_of_scope_node(self, state: TaxSaathiState) -> dict[str, Any]:
        lang = state.get("language", "en")
        fsm_state = FSMState(state.get("fsm_state", FSMState.STATE_READINESS_AND_CONSENT.value))
        sub_step = SubStep(state.get("sub_step", SubStep.GREET_LANGUAGE.value))
        bridge = resume_bridge_copy(fsm_state, sub_step, lang)
        return {"reply_text": f"{out_of_scope_copy(lang)}\n\n---\n{bridge}", "reply_buttons": []}

    def _flow_and_tax_node(self, state: TaxSaathiState) -> dict[str, Any]:
        """Offline deterministic 6-stage flow used when GEMINI_API_KEY is not configured."""
        phone = state["phone_number"]
        is_first_turn = not bool(state.get("is_initialized"))
        fsm_state = FSMState(state.get("fsm_state", FSMState.STATE_READINESS_AND_CONSENT.value))
        sub_step = SubStep(state.get("sub_step", SubStep.GREET_LANGUAGE.value))
        lang = state.get("language", "en")
        consent_given = bool(state.get("consent_given", False))
        data: dict[str, Any] = dict(state.get("collected_data") or {})

        text = (state.get("incoming_text") or "").strip()
        btn = (state.get("button_id") or "").strip().lower()
        low = text.lower()
        slots: dict[str, Any] = dict(state.get("extracted_slots") or {})
        extracted_doc = state.get("extracted_doc")
        request_base_url = state.get("request_base_url")

        if slots:
            if "language" in slots and slots["language"] in {"en", "hinglish", "hi"}:
                lang = slots["language"]
            for key in (
                "platform_name", "business_code", "digital_gross_receipts", "cash_gross_receipts",
                "total_tds_deducted", "first_name", "last_name", "father_name", "pan", "dob",
                "bank_name", "ifsc_code", "account_number", "residence_no", "locality_or_area",
                "city_or_town", "pin_code",
            ):
                if key in slots and slots[key] not in (None, ""):
                    data[key] = slots[key]

        state_before = fsm_state.value
        reply_text = ""
        reply_buttons: list[QuickReplyButton] = []
        document_url = None
        document_filename = None
        json_download_url = None
        pdf_download_url = None
        reply_metadata: dict[str, Any] = {}

        if fsm_state == FSMState.STATE_READINESS_AND_CONSENT:
            if is_first_turn and not btn and not slots:
                reply_text, reply_buttons = greeting_copy()
            elif sub_step == SubStep.GREET_LANGUAGE:
                if btn == "lang_hinglish" or "hinglish" in low:
                    lang = "hinglish"
                    sub_step = SubStep.CHECK_AADHAAR_MOBILE
                    reply_text, reply_buttons = aadhaar_check_copy(lang)
                elif btn == "lang_hi" or "hindi" in low:
                    lang = "hi"
                    sub_step = SubStep.CHECK_AADHAAR_MOBILE
                    reply_text, reply_buttons = aadhaar_check_copy(lang)
                elif btn == "lang_en" or "english" in low:
                    lang = "en"
                    sub_step = SubStep.CHECK_AADHAAR_MOBILE
                    reply_text, reply_buttons = aadhaar_check_copy(lang)
                else:
                    reply_text, reply_buttons = greeting_copy()
            elif sub_step == SubStep.CHECK_AADHAAR_MOBILE:
                data["aadhaar_mobile_linked"] = btn == "aadhaar_yes" or low in {"yes", "y", "haan", "ha"}
                sub_step = SubStep.CHECK_BANK_PREVALIDATED
                reply_text, reply_buttons = bank_check_copy(lang)
            elif sub_step == SubStep.CHECK_BANK_PREVALIDATED:
                data["bank_prevalidated"] = btn == "bank_yes" or low in {"yes", "y", "haan", "ha"}
                sub_step = SubStep.CONFIRM_CONSENT
                reply_text, reply_buttons = consent_copy(lang)
            elif sub_step == SubStep.CONFIRM_CONSENT:
                if btn == "consent_no" or low in {"no", "n", "nahi"}:
                    reply_text = "No problem! Whenever you're ready, tap 'I Agree, Start'."
                    reply_buttons = [QuickReplyButton("consent_yes", "I Agree, Start")]
                else:
                    consent_given = True
                    data["consent_given"] = True
                    fsm_state = FSMState.STATE_DOCUMENT_OR_CHAT_INTAKE
                    sub_step = SubStep.AWAIT_DOC_OR_MANUAL
                    reply_text, reply_buttons = intake_prompt_copy(lang)

        elif fsm_state == FSMState.STATE_DOCUMENT_OR_CHAT_INTAKE:
            if extracted_doc and (
                int(extracted_doc.get("digital_gross_receipts", 0)) > 0 or int(extracted_doc.get("total_tds_deducted", 0)) > 0
            ):
                data["digital_gross_receipts"] = int(extracted_doc.get("digital_gross_receipts", 0))
                data["cash_gross_receipts"] = int(extracted_doc.get("cash_gross_receipts", 0))
                data["total_tds_deducted"] = int(extracted_doc.get("total_tds_deducted", 0))
                data["platform_name"] = extracted_doc.get("platform_name") or "Swiggy"
                data["tds_entries"] = extracted_doc.get("tds_entries") or []
                fsm_state, sub_step, reply_text, reply_buttons = self._prepare_stage_3(data, lang)
            elif btn == "intake_demo_a":
                data.update({"platform_name": "Swiggy", "business_code": BusinessNatureCode.COURIER_DELIVERY.value, "digital_gross_receipts": 1_80_000, "cash_gross_receipts": 0, "total_tds_deducted": 1_800})
                self._ensure_default_tds_entry(data)
                fsm_state, sub_step, reply_text, reply_buttons = self._prepare_stage_3(data, lang)
            elif btn == "intake_demo_b":
                data.update({"platform_name": "Zomato", "business_code": BusinessNatureCode.COURIER_DELIVERY.value, "digital_gross_receipts": 4_00_000, "cash_gross_receipts": 0, "total_tds_deducted": 4_000})
                self._ensure_default_tds_entry(data)
                fsm_state, sub_step, reply_text, reply_buttons = self._prepare_stage_3(data, lang)
            elif data.get("digital_gross_receipts", 0) > 0 and "total_tds_deducted" in data and not btn:
                self._ensure_default_tds_entry(data)
                fsm_state, sub_step, reply_text, reply_buttons = self._prepare_stage_3(data, lang)
            elif sub_step == SubStep.AWAIT_DOC_OR_MANUAL:
                if btn == "intake_manual" or "manual" in low:
                    sub_step = SubStep.MANUAL_PLATFORM
                    reply_text = "Which gig platform do you mainly work with?"
                    reply_buttons = [
                        QuickReplyButton("plat_delivery", "Swiggy / Zomato"),
                        QuickReplyButton("plat_ride", "Uber / Ola"),
                        QuickReplyButton("plat_other", "Other Gig App"),
                    ]
                else:
                    reply_text, reply_buttons = intake_prompt_copy(lang)
            elif sub_step == SubStep.MANUAL_PLATFORM:
                data["platform_name"] = "Uber / Ola" if btn == "plat_ride" else "Swiggy / Zomato"
                data["business_code"] = (
                    BusinessNatureCode.PASSENGER_TRANSPORT.value if btn == "plat_ride" else BusinessNatureCode.COURIER_DELIVERY.value
                )
                sub_step = SubStep.MANUAL_GROSS_RECEIPTS
                reply_text = "What were your total annual digital payouts for FY 2025–26 (in ₹)?"
            elif sub_step == SubStep.MANUAL_GROSS_RECEIPTS:
                amt = data.get("digital_gross_receipts") or self._parse_int(text)
                if not amt or int(amt) <= 0:
                    reply_text = "Please enter a valid annual payout amount in rupees."
                else:
                    data["digital_gross_receipts"] = int(amt)
                    sub_step = SubStep.MANUAL_TDS_AMOUNT
                    reply_text = "How much total TDS was deducted in Form 26AS / AIS (in ₹)?"
            elif sub_step == SubStep.MANUAL_TDS_AMOUNT:
                tds = slots.get("total_tds_deducted") if "total_tds_deducted" in slots else self._parse_int(text)
                if tds is None or int(tds) < 0:
                    reply_text = "Please enter a valid TDS amount in rupees."
                else:
                    data["total_tds_deducted"] = int(tds)
                    self._ensure_default_tds_entry(data)
                    fsm_state, sub_step, reply_text, reply_buttons = self._prepare_stage_3(data, lang)

        elif fsm_state == FSMState.STATE_RECONCILE_AND_GUARDRAILS:
            flags = TaxpayerProfileFlags(
                wants_actual_expense_deductions=(btn == "exp_actual" or "actual" in low),
                has_foreign_assets_or_income=(btn == "exp_complex" or "foreign" in low),
                has_capital_gains_stcg_or_ltcg_above_125k=(btn == "exp_complex" or "capital" in low),
            )
            guardrail = GuardrailEvaluator.evaluate(
                digital_gross_receipts=int(data.get("digital_gross_receipts", 0)),
                cash_gross_receipts=int(data.get("cash_gross_receipts", 0)),
                total_tds_deducted=int(data.get("total_tds_deducted", 0)),
                flags=flags,
            )
            if guardrail.escalate_to_ca:
                fsm_state = FSMState.STATE_ESCALATED_CA_REVIEW
                sub_step = SubStep.ESCALATED
                with self.db.session() as db_sess:
                    db_sess.add(
                        EscalationCase(
                            phone_hash=hash_phone(phone),
                            phone_masked=mask_phone(phone),
                            case_type="ITR3_COMPLEX",
                            summary="; ".join(guardrail.reasons),
                            payload_json=json.dumps({"reasons": guardrail.reasons}),
                        )
                    )
                reply_text = "CA Review Required\n" + "\n".join(guardrail.reasons)
            else:
                fsm_state = FSMState.STATE_CONFIRM_DETAILS_AND_CALC
                sub_step, reply_text, reply_buttons = self._next_missing_stage4_prompt(data, lang)

        elif fsm_state == FSMState.STATE_CONFIRM_DETAILS_AND_CALC:
            if sub_step == SubStep.CONFIRM_SUMMARY:
                if btn == "confirm_restart":
                    for k in ("first_name", "last_name", "father_name", "pan", "dob", "bank_name", "ifsc_code", "account_number", "residence_no", "locality_or_area", "city_or_town", "pin_code"):
                        data.pop(k, None)
                    sub_step, reply_text, reply_buttons = self._next_missing_stage4_prompt(data, lang)
                else:
                    eri_result = self._execute_stage_5_generation(phone, data, request_base_url=request_base_url)
                    fsm_state = FSMState.STATE_POST_FILING_REMINDERS
                    sub_step = SubStep.HANDOFF_DELIVERED
                    reply_text = eri_result.summary_message + "\n\nWould you like WhatsApp reminders for the 30-day e-Verify deadline?"
                    reply_buttons = [QuickReplyButton("remind_yes", "Yes, Remind Me"), QuickReplyButton("remind_no", "No Thanks")]
                    document_url = eri_result.pdf_download_url
                    document_filename = eri_result.pdf_file_path.name if eri_result.pdf_file_path else None
                    json_download_url = eri_result.json_download_url
                    pdf_download_url = eri_result.pdf_download_url
                    reply_metadata = {"eri_mode": eri_result.mode, "acknowledgement_no": eri_result.acknowledgement_no, "refund_due": eri_result.computation.refund_due}
            else:
                self._parse_stage4_step_input(sub_step, text, data)
                next_sub, prompt_text, prompt_btns = self._next_missing_stage4_prompt(data, lang)
                if next_sub == sub_step:
                    reply_text = "Please provide the requested detail to continue."
                else:
                    sub_step, reply_text, reply_buttons = next_sub, prompt_text, prompt_btns

        elif fsm_state in {FSMState.STATE_GENERATE_JSON_AND_HANDOFF, FSMState.STATE_POST_FILING_REMINDERS}:
            if btn == "remind_yes" or low in {"yes", "y", "haan", "ha"}:
                with self.db.session() as db_sess:
                    for r_type in ("30_day_everify", "refund_15_45_day", "july_31_deadline"):
                        existing_rem = (
                            db_sess.query(ReminderOptIn)
                            .filter(ReminderOptIn.phone_number == phone, ReminderOptIn.reminder_type == r_type)
                            .first()
                        )
                        if existing_rem is not None:
                            existing_rem.active = True
                        else:
                            db_sess.add(ReminderOptIn(phone_number=phone, reminder_type=r_type, active=True))
                sub_step = SubStep.REMINDERS_COMPLETE
                reply_text = "Reminders Activated! We'll remind you about the 30-day e-Verify deadline and 15–45 day refund window."
            else:
                sub_step = SubStep.REMINDERS_COMPLETE
                reply_text = "All set! Remember to e-Verify within 30 days on incometax.gov.in."

        else:
            reply_text = "Your session is flagged for human CA review on our dashboard."

        self._sync_dashboard_session(
            phone=phone, fsm_state=fsm_state.value, sub_step=sub_step.value,
            language=lang, consent_given=consent_given, data=data, state_before=state_before,
        )
        return {
            "is_initialized": True,
            "fsm_state": fsm_state.value,
            "sub_step": sub_step.value,
            "language": lang,
            "consent_given": consent_given,
            "collected_data": data,
            "reply_text": reply_text,
            "reply_buttons": _serialize_buttons(reply_buttons),
            "document_url": document_url,
            "document_filename": document_filename,
            "json_download_url": json_download_url,
            "pdf_download_url": pdf_download_url,
            "reply_metadata": reply_metadata,
        }

    def _persona_and_privacy_node(self, state: TaxSaathiState) -> dict[str, Any]:
        """Enforce lock-screen line-1 PII guard and maintain rolling 16-turn conversational memory."""
        lang = state.get("language", "hinglish")
        raw_reply = state.get("reply_text", "")
        safe_reply = sanitize_for_lockscreen(raw_reply, lang)

        if state.get("intent") == MessageIntent.DELETE_DATA.value:
            return {"reply_text": safe_reply, "messages": []}

        history = list(state.get("messages") or [])
        btn = (state.get("button_id") or "").strip().lower()
        user_msg = (state.get("incoming_text") or BUTTON_TO_NATURAL_TEXT.get(btn, btn) or "").strip()
        if user_msg:
            history.append({"role": "user", "text": user_msg[:360]})
        if safe_reply:
            history.append({"role": "assistant", "text": safe_reply[:500]})
        history = history[-MAX_HISTORY_TURNS:]

        return {"reply_text": safe_reply, "messages": history}

    # ------------------------------------------------------------------
    # Shared Deterministic Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _ensure_default_tds_entry(data: dict[str, Any]) -> None:
        sync_tds_entries(data)

    @staticmethod
    def _prepare_stage_3(data: dict[str, Any], lang: str) -> tuple[FSMState, SubStep, str, list[QuickReplyButton]]:
        entries = [TDSEntry(**e) for e in data.get("tds_entries", [])]
        diag = TDSClassifier.diagnose(entries)
        gross = int(data.get("digital_gross_receipts", 0))
        tds = int(data.get("total_tds_deducted", 0))
        calc = TaxCalculator.calculate(
            TaxComputationInput(
                assessment_year=AssessmentYear.AY_2026_27,
                digital_gross_receipts=gross,
                cash_gross_receipts=int(data.get("cash_gross_receipts", 0)),
                total_tds_deducted=tds,
            )
        )
        alert_block = ""
        if diag.has_206aa_no_pan_deduction:
            alert_block = "⚠️ 20% TDS Alert (Section 206AA):\n" + "\n".join(diag.alerts) + "\n\n"
        text, buttons = stage3_eligibility_copy(
            lang=lang, gross=gross, tds=tds, profit=calc.declared_business_profit,
            tax_payable=calc.tax_payable, refund_due=calc.refund_due, alert_block=alert_block,
        )
        return FSMState.STATE_RECONCILE_AND_GUARDRAILS, SubStep.CHECK_ACTUAL_EXPENSES_OR_COMPLEX, text, buttons

    @staticmethod
    def _parse_stage4_step_input(sub_step: SubStep, text: str, data: dict[str, Any]) -> None:
        parts = [p.strip() for p in text.split(",") if p.strip()]
        if sub_step == SubStep.COLLECT_NAME_FATHER and len(parts) >= 2:
            name_tokens = parts[0].split()
            if name_tokens and not data.get("first_name"):
                data["first_name"] = name_tokens[0]
                data["last_name"] = " ".join(name_tokens[1:]) if len(name_tokens) > 1 else name_tokens[0]
            if not data.get("father_name"):
                data["father_name"] = parts[1]
        elif sub_step == SubStep.COLLECT_PAN_DOB:
            if pan_m := PAN_RE.search(text.upper()):
                data["pan"] = pan_m.group(1)
            if dob_m := DATE_RE.search(text):
                raw_dob = dob_m.group(1)
                if raw_dob[2] in "/-":
                    dd, mm, yyyy = re.split(r"[/-]", raw_dob)
                    raw_dob = f"{yyyy}-{mm}-{dd}"
                data["dob"] = raw_dob
        elif sub_step == SubStep.COLLECT_BANK_DETAILS:
            ifsc_m = IFSC_RE.search(text.upper())
            if ifsc_m and len(parts) >= 3:
                data["bank_name"] = parts[0]
                data["ifsc_code"] = ifsc_m.group(1)
                data["account_number"] = re.sub(r"\s+", "", parts[-1])
        elif sub_step == SubStep.COLLECT_ADDRESS:
            pin_m = PIN_RE.search(text)
            if pin_m and len(parts) >= 3:
                data["residence_no"] = parts[0]
                data["locality_or_area"] = parts[1]
                data["city_or_town"] = parts[2]
                data["pin_code"] = pin_m.group(1)

    @staticmethod
    def _next_missing_stage4_prompt(data: dict[str, Any], lang: str) -> tuple[SubStep, str, list[QuickReplyButton]]:
        if not (data.get("first_name") and data.get("father_name")):
            return SubStep.COLLECT_NAME_FATHER, "Step 4: Send your Full Name and Father's Name (e.g. Ravi Kumar, Suresh Kumar).", []
        if not (data.get("pan") and data.get("dob")):
            return SubStep.COLLECT_PAN_DOB, "Now send your 10-character PAN and DOB (YYYY-MM-DD).", []
        if not (data.get("bank_name") and data.get("ifsc_code") and data.get("account_number")):
            return SubStep.COLLECT_BANK_DETAILS, "Send your pre-validated Bank Name, IFSC, and Account Number.", []
        if not (data.get("residence_no") and data.get("locality_or_area") and data.get("city_or_town") and data.get("pin_code")):
            return SubStep.COLLECT_ADDRESS, "Send your House/Flat No, Area, City, and 6-digit PIN.", []

        calc = TaxCalculator.calculate(
            TaxComputationInput(
                assessment_year=AssessmentYear.AY_2026_27,
                digital_gross_receipts=int(data.get("digital_gross_receipts", 0)),
                cash_gross_receipts=int(data.get("cash_gross_receipts", 0)),
                total_tds_deducted=int(data.get("total_tds_deducted", 0)),
            )
        )
        summary = (
            "Your ITR-4 Tax Summary (AY 2026–27) ✅\n"
            f"Name: {data['first_name']} {data.get('last_name', '')} (PAN: {mask_pan(data['pan'])})\n"
            f"Declared Profit: Rs. {calc.declared_business_profit:,} | Tax: Rs. {calc.tax_payable:,} | Refund: Rs. {calc.refund_due:,}\n"
            "Tap Confirm & Generate to build your ITR-4 JSON!"
        )
        return (
            SubStep.CONFIRM_SUMMARY,
            summary,
            [QuickReplyButton("confirm_generate", "Confirm & Generate"), QuickReplyButton("confirm_restart", "Edit Details")],
        )

    def _execute_stage_5_generation(self, phone: str, data: dict[str, Any], request_base_url: str | None = None) -> ERIResult:
        self._ensure_default_tds_entry(data)
        entries = [TDSEntry(**e) for e in data.get("tds_entries", [])]
        filing = ITR4FilingInput(
            assessment_year=AssessmentYear.AY_2026_27,
            personal=PersonalDetails(
                first_name=data["first_name"],
                last_name=data.get("last_name") or data["first_name"],
                father_name=data["father_name"],
                pan=data["pan"],
                dob=date.fromisoformat(data["dob"]),
                mobile=phone[-10:].zfill(10),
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
            business_code=BusinessNatureCode(data.get("business_code", BusinessNatureCode.COURIER_DELIVERY.value)),
            digital_gross_receipts=int(data.get("digital_gross_receipts", 0)),
            cash_gross_receipts=int(data.get("cash_gross_receipts", 0)),
            tds_entries=entries,
        )
        result = self.eri_gateway.process_return(filing, base_url=request_base_url)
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
        return result

    def _sync_dashboard_session(
        self, phone: str, fsm_state: str, sub_step: str, language: str,
        consent_given: bool, data: dict[str, Any], state_before: str,
    ) -> None:
        # Minimize PII at rest in user_sessions: mask PAN, bank account, and Aadhaar
        safe_data = dict(data)
        if safe_data.get("pan"):
            safe_data["pan"] = mask_pan(str(safe_data["pan"]))
        if safe_data.get("account_number"):
            acct = str(safe_data["account_number"])
            safe_data["account_number"] = f"XXXX{acct[-4:]}" if len(acct) >= 4 else "XXXX"
        if safe_data.get("aadhaar_no"):
            aadh = str(safe_data["aadhaar_no"])
            safe_data["aadhaar_no"] = f"XXXXXXXX{aadh[-4:]}" if len(aadh) >= 4 else "XXXXXXXXXXXX"

        with self.db.session() as db_sess:
            sess = db_sess.get(UserSession, phone)
            if sess is None:
                sess = UserSession(phone_number=phone)
                db_sess.add(sess)
            sess.state = fsm_state
            sess.sub_step = sub_step
            sess.language = language
            sess.consent_given = consent_given
            sess.data_json = json.dumps(safe_data)
            db_sess.add(
                AuditLog(
                    phone_hash=hash_phone(phone),
                    event_type="LANGGRAPH_TRANSITION",
                    state_before=state_before,
                    state_after=fsm_state,
                    intent=MessageIntent.FLOW_INPUT.value,
                    details_json=json.dumps({"sub_step": sub_step}),
                )
            )

    @staticmethod
    def _parse_int(text: str) -> int | None:
        cleaned = text.replace("₹", "").replace("Rs.", "").replace("rs.", "").strip()
        match = NUMBER_RE.search(cleaned)
        if not match:
            return None
        return int(match.group(1).replace(",", ""))
