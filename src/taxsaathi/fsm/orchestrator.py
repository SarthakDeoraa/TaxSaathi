"""ConversationOrchestrator backed by LangGraph StateGraph + SqliteSaver."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from taxsaathi.ai.audio_transcriber import AudioTranscriber
from taxsaathi.ai.document_extractor import DocumentExtractor
from taxsaathi.ai.intent_router import IntentRouter
from taxsaathi.ai.llm_client import LLMClient
from taxsaathi.config import Settings, get_settings
from taxsaathi.db.database import Database
from taxsaathi.eri.gateway import ERIGateway
from taxsaathi.fsm.messages import QuickReplyButton
from taxsaathi.graph.builder import TaxSaathiGraphRunner
from taxsaathi.rag.retriever import TaxKnowledgeRAG


@dataclass
class IncomingMessage:
    phone_number: str
    text: str = ""
    button_id: str | None = None
    media_bytes: bytes | None = None
    media_mime_type: str | None = None
    media_filename: str | None = None
    request_base_url: str | None = None


@dataclass
class BotReply:
    text: str
    state: str
    sub_step: str
    intent: str
    buttons: list[QuickReplyButton] = field(default_factory=list)
    document_url: str | None = None
    document_filename: str | None = None
    json_download_url: str | None = None
    pdf_download_url: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class ConversationOrchestrator:
    """Thin public facade over the LangGraph TaxSaathiGraphRunner."""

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
        self.runner = TaxSaathiGraphRunner(
            db=db,
            settings=self.settings,
            rag=rag,
            intent_router=intent_router,
            document_extractor=document_extractor,
            audio_transcriber=audio_transcriber,
            eri_gateway=eri_gateway,
            llm_client=llm_client,
        )

    def get_mermaid_diagram(self) -> str:
        return self.runner.get_mermaid_diagram()

    def handle_message(self, incoming: IncomingMessage) -> BotReply:
        res = self.runner.invoke_turn(
            phone_number=incoming.phone_number,
            text=incoming.text,
            button_id=incoming.button_id,
            media_bytes=incoming.media_bytes,
            media_mime_type=incoming.media_mime_type,
            media_filename=incoming.media_filename,
            request_base_url=incoming.request_base_url,
        )
        buttons = [
            QuickReplyButton(id=b["id"], title=b["title"])
            for b in (res.get("reply_buttons") or [])
        ]
        return BotReply(
            text=res.get("reply_text", ""),
            state=res.get("fsm_state", ""),
            sub_step=res.get("sub_step", ""),
            intent=res.get("intent", "FLOW_INPUT"),
            buttons=buttons,
            document_url=res.get("document_url"),
            document_filename=res.get("document_filename"),
            json_download_url=res.get("json_download_url"),
            pdf_download_url=res.get("pdf_download_url"),
            metadata=res.get("reply_metadata") or {},
        )
