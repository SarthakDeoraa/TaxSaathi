"""Typed LangGraph state schema and ephemeral in-memory runtime stores (keeps SqliteSaver lean)."""

from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, TypedDict


@dataclass
class EphemeralMedia:
    data: bytes
    mime_type: str
    filename: str | None = None
    created_at: float = field(default_factory=time.monotonic)
    attempts: int = 0


@dataclass
class EphemeralBrainScratchpad:
    """Holds non-JSON-serializable google.genai Content objects for a single multi-hop turn."""

    contents: list[Any] = field(default_factory=list)
    pending_tool_calls: list[dict[str, Any]] = field(default_factory=list)
    hop_count: int = 0
    tools_used: list[str] = field(default_factory=list)


class EphemeralMediaStore:
    """Thread-safe, TTL-bounded in-memory store for turn media, scratchpads, and pending encrypted PDFs."""

    def __init__(self, pending_ttl_seconds: float = 900.0, max_pending_pdfs: int = 128) -> None:
        self._lock = threading.Lock()
        self._pending_ttl = pending_ttl_seconds
        self._max_pending = max_pending_pdfs
        self._items: dict[str, EphemeralMedia] = {}
        self._scratchpads: dict[str, EphemeralBrainScratchpad] = {}
        self._pending_encrypted_pdfs: OrderedDict[str, EphemeralMedia] = OrderedDict()

    def purge_expired(self) -> int:
        now = time.monotonic()
        cutoff = now - self._pending_ttl
        removed = 0
        with self._lock:
            expired_phones = [
                phone for phone, media in self._pending_encrypted_pdfs.items() if media.created_at < cutoff
            ]
            for phone in expired_phones:
                self._pending_encrypted_pdfs.pop(phone, None)
                removed += 1
            expired_items = [ref for ref, media in self._items.items() if media.created_at < cutoff]
            for ref in expired_items:
                self._items.pop(ref, None)
                removed += 1
        return removed

    def put_pending_pdf(self, phone: str, media: EphemeralMedia) -> None:
        with self._lock:
            self._pending_encrypted_pdfs[phone] = media
            self._pending_encrypted_pdfs.move_to_end(phone)
            while len(self._pending_encrypted_pdfs) > self._max_pending:
                self._pending_encrypted_pdfs.popitem(last=False)

    def pop_pending_pdf(self, phone: str) -> EphemeralMedia | None:
        with self._lock:
            media = self._pending_encrypted_pdfs.pop(phone, None)
            if media is not None and (time.monotonic() - media.created_at) > self._pending_ttl:
                return None
            return media

    def has_pending_pdf(self, phone: str) -> bool:
        with self._lock:
            media = self._pending_encrypted_pdfs.get(phone)
            if media is None:
                return False
            if (time.monotonic() - media.created_at) > self._pending_ttl:
                self._pending_encrypted_pdfs.pop(phone, None)
                return False
            return True

    def put(self, data: bytes, mime_type: str, filename: str | None = None) -> str:
        ref_id = uuid.uuid4().hex
        with self._lock:
            self._items[ref_id] = EphemeralMedia(data=data, mime_type=mime_type, filename=filename)
        return ref_id

    def pop(self, ref_id: str | None) -> EphemeralMedia | None:
        if not ref_id:
            return None
        with self._lock:
            return self._items.pop(ref_id, None)

    def create_scratchpad(self) -> str:
        run_id = uuid.uuid4().hex
        with self._lock:
            self._scratchpads[run_id] = EphemeralBrainScratchpad()
        return run_id

    def get_scratchpad(self, run_id: str | None) -> EphemeralBrainScratchpad | None:
        if not run_id:
            return None
        with self._lock:
            return self._scratchpads.get(run_id)

    def pop_scratchpad(self, run_id: str | None) -> EphemeralBrainScratchpad | None:
        if not run_id:
            return None
        with self._lock:
            return self._scratchpads.pop(run_id, None)


class TaxSaathiState(TypedDict, total=False):
    """Persisted LangGraph state for each WhatsApp rider thread (thread_id = phone_number)."""

    # --- Persisted across turns ---
    phone_number: str
    is_initialized: bool
    fsm_state: str
    sub_step: str
    language: str  # en | hinglish | hi
    consent_given: bool
    collected_data: dict[str, Any]
    messages: list[dict[str, str]]  # Rolling window of last 16 {role, text} turns

    # --- Transient per-turn inputs (reset on each invoke) ---
    incoming_text: str
    button_id: str | None
    media_ref_id: str | None
    brain_run_id: str | None
    request_base_url: str | None
    has_doc_media: bool
    extracted_doc: dict[str, Any] | None

    # --- Per-turn routing & tool loop ---
    intent: str
    extracted_slots: dict[str, Any]
    brain_next_action: str  # tool_calls | final_reply | fallback_offline
    llm_calls_this_turn: int

    # --- Per-turn outputs ---
    reply_text: str
    reply_buttons: list[dict[str, str]]
    document_url: str | None
    document_filename: str | None
    json_download_url: str | None
    pdf_download_url: str | None
    reply_metadata: dict[str, Any]
