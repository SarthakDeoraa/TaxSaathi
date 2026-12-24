"""End-to-end integration test for the Six-Stage Zero-OTP FSM, mid-flow TAX_DOUBT interruption, and DELETE MY DATA."""

import json
from pathlib import Path

from taxsaathi.config import Settings
from taxsaathi.db.database import Database
from taxsaathi.db.models import ExportRecord, UserSession
from taxsaathi.fsm.orchestrator import ConversationOrchestrator, IncomingMessage
from taxsaathi.fsm.states import FSMState
from taxsaathi.rag.embeddings import EmbeddingProvider
from taxsaathi.rag.indexer import KnowledgeBaseIndexer
from taxsaathi.rag.retriever import TaxKnowledgeRAG


def _make_orchestrator(tmp_path: Path, eri_mode: str = "json_export") -> tuple[ConversationOrchestrator, Database]:
    kb_dir = Path(__file__).resolve().parents[2] / "knowledge_base" / "ay_2026_27"
    schema_path = Path(__file__).resolve().parents[2] / "schemas" / "ITR-4_2026_Main_V1.1.json"
    settings = Settings(
        eri_mode=eri_mode,
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        checkpoint_db_path=str(tmp_path / "checkpoints.db"),
        vector_db_path=str(tmp_path / "rag.db"),
        exports_dir=str(tmp_path / "exports"),
        knowledge_base_dir=str(kb_dir),
        schema_path=str(schema_path),
        gemini_api_key="",
    )
    settings.ensure_dirs()
    db = Database(settings.database_url)
    db.create_tables()

    embedder = EmbeddingProvider(settings=settings, force_offline=True)
    KnowledgeBaseIndexer(db_path=settings.vector_db_path, kb_dir=kb_dir, embedder=embedder, settings=settings).rebuild()
    rag = TaxKnowledgeRAG(db_path=settings.vector_db_path, kb_dir=kb_dir, embedder=embedder, settings=settings)
    return ConversationOrchestrator(db=db, settings=settings, rag=rag), db


def test_full_six_stage_zero_otp_flow_with_mid_flow_tax_doubt(tmp_path: Path) -> None:
    orch, db = _make_orchestrator(tmp_path, eri_mode="json_export")
    phone = "919876543210"

    # Stage 1: Greeting -> Language -> Aadhaar -> Bank -> Consent
    r1 = orch.handle_message(IncomingMessage(phone_number=phone, text="Hi"))
    assert r1.state == FSMState.STATE_READINESS_AND_CONSENT.value
    assert len(r1.buttons) == 3

    orch.handle_message(IncomingMessage(phone_number=phone, button_id="lang_hinglish"))
    orch.handle_message(IncomingMessage(phone_number=phone, button_id="aadhaar_yes"))
    orch.handle_message(IncomingMessage(phone_number=phone, button_id="bank_yes"))
    r_stage2 = orch.handle_message(IncomingMessage(phone_number=phone, button_id="consent_yes"))
    assert r_stage2.state == FSMState.STATE_DOCUMENT_OR_CHAT_INTAKE.value

    # Mid-flow Interrupt-and-Resume: Rider asks a TAX_DOUBT during Stage 2!
    r_doubt = orch.handle_message(IncomingMessage(phone_number=phone, text="Swiggy ne 20% TDS kyun kaata?"))
    assert r_doubt.intent == "TAX_DOUBT"
    assert r_doubt.state == FSMState.STATE_DOCUMENT_OR_CHAT_INTAKE.value  # State MUST NOT mutate!
    assert "Wapas Step 2" in r_doubt.text

    # Stage 2 resumes seamlessly (Sample B: ₹4,00,000 / ₹4,000 TDS)
    r_stage3 = orch.handle_message(IncomingMessage(phone_number=phone, button_id="intake_demo_b"))
    assert r_stage3.state == FSMState.STATE_RECONCILE_AND_GUARDRAILS.value

    # Stage 3 -> Stage 4 (Simple ITR-4)
    r_stage4 = orch.handle_message(IncomingMessage(phone_number=phone, button_id="exp_itr4"))
    assert r_stage4.state == FSMState.STATE_CONFIRM_DETAILS_AND_CALC.value

    # Stage 4: Collect Name/Father, PAN/DOB, Bank, Address, Confirm
    orch.handle_message(IncomingMessage(phone_number=phone, text="Ravi Kumar, Suresh Kumar"))
    orch.handle_message(IncomingMessage(phone_number=phone, text="ABCDE1234F, 1996-05-14"))
    orch.handle_message(IncomingMessage(phone_number=phone, text="State Bank of India, SBIN0001234, 123456789012"))
    r_summary = orch.handle_message(IncomingMessage(phone_number=phone, text="14B, Indiranagar, Bengaluru, 560038"))
    # Lock-screen safety: line 1 must not leak PAN or exact rupee amount
    assert "ABCDE1234F" not in r_summary.text.splitlines()[0]
    assert "4,000" in r_summary.text

    # Stage 5: Confirm & Generate ITR-4 JSON + Handoff PDF
    r_gen = orch.handle_message(IncomingMessage(phone_number=phone, button_id="confirm_generate"))
    assert r_gen.state == FSMState.STATE_POST_FILING_REMINDERS.value
    assert r_gen.json_download_url is not None
    assert r_gen.pdf_download_url is not None
    assert r_gen.metadata["eri_mode"] == "json_export"
    assert r_gen.metadata["refund_due"] == 4_000

    # Verify exported JSON file exists and is valid ITR-4
    with db.session() as s:
        rec = s.query(ExportRecord).first()
        assert rec is not None
        payload = json.loads(Path(rec.json_path).read_text(encoding="utf-8"))
        assert payload["ITR"]["ITR4"]["Refund"]["RefundDue"] == 4_000
        assert Path(rec.pdf_path).exists()

    # Stage 6: Opt into reminders
    r_rem = orch.handle_message(IncomingMessage(phone_number=phone, button_id="remind_yes"))
    assert "30-day" in r_rem.text

    # Privacy Wipe: DELETE MY DATA
    r_del = orch.handle_message(IncomingMessage(phone_number=phone, text="DELETE MY DATA"))
    assert r_del.intent == "DELETE_DATA"
    with db.session() as s:
        assert s.get(UserSession, phone) is None
