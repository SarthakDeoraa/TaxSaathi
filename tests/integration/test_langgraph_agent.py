"""Dedicated tests for LangGraph StateGraph, SqliteSaver persistence, multi-slot Hinglish extraction, and token efficiency."""

import sqlite3
from pathlib import Path

from conftest import build_test_orchestrator

from taxsaathi.fsm.orchestrator import ConversationOrchestrator, IncomingMessage
from taxsaathi.fsm.states import FSMState, SubStep
from taxsaathi.graph.prompts import extract_slots_regex


def test_regex_multi_slot_hinglish_extraction() -> None:
    slots = extract_slots_regex("Swiggy se saal ka 4 lakh kamaya aur 4000 TDS kata, PAN ABCDE1234F, DOB 14-05-1996")
    assert slots["platform_name"] == "Swiggy"
    assert slots["business_code"] == "12001"
    assert slots["digital_gross_receipts"] == 4_00_000
    assert slots["total_tds_deducted"] == 4_000
    assert slots["pan"] == "ABCDE1234F"
    assert slots["dob"] == "1996-05-14"

    uber_slots = extract_slots_regex("Uber chalata hu 1.8L annual earnings aur 36k TDS")
    assert uber_slots["platform_name"] == "Uber"
    assert uber_slots["business_code"] == "11003"
    assert uber_slots["digital_gross_receipts"] == 1_80_000
    assert uber_slots["total_tds_deducted"] == 36_000


def test_langgraph_multi_slot_natural_jump_ahead_and_zero_llm_fast_path(tmp_path: Path) -> None:
    """Natural Hinglish intake message fills platform + gross + TDS in ONE turn and skips straight to Stage 3."""
    orch, _, _ = build_test_orchestrator(tmp_path)
    phone = "919800112233"

    r0 = orch.handle_message(IncomingMessage(phone_number=phone, text="Hi"))
    assert r0.metadata["orchestrator"] == "langgraph"
    assert r0.metadata["llm_calls_this_turn"] == 0

    orch.handle_message(IncomingMessage(phone_number=phone, button_id="lang_hinglish"))
    orch.handle_message(IncomingMessage(phone_number=phone, button_id="aadhaar_yes"))
    orch.handle_message(IncomingMessage(phone_number=phone, button_id="bank_yes"))
    r_intake = orch.handle_message(IncomingMessage(phone_number=phone, button_id="consent_yes"))
    assert r_intake.state == FSMState.STATE_DOCUMENT_OR_CHAT_INTAKE.value
    assert r_intake.metadata["llm_calls_this_turn"] == 0

    # Rider dumps Swiggy + 4 lakh + 4000 TDS in ONE natural Hinglish sentence!
    r_jump = orch.handle_message(
        IncomingMessage(phone_number=phone, text="Swiggy se saal ka 4 lakh kamaya aur 4000 TDS kata")
    )
    assert r_jump.state == FSMState.STATE_RECONCILE_AND_GUARDRAILS.value
    assert "4,000" in r_jump.text
    assert r_jump.metadata["llm_calls_this_turn"] == 0

    # Advance to Stage 4 and supply Name + Father + PAN + DOB in one turn -> jumps straight to Bank!
    orch.handle_message(IncomingMessage(phone_number=phone, button_id="exp_itr4"))
    r_bank = orch.handle_message(
        IncomingMessage(phone_number=phone, text="Ravi Kumar, Suresh Kumar, ABCDE1234F, 14-05-1996")
    )
    assert r_bank.state == FSMState.STATE_CONFIRM_DETAILS_AND_CALC.value
    assert r_bank.sub_step == SubStep.COLLECT_BANK_DETAILS.value


def test_sqlite_saver_persists_across_orchestrator_restarts_and_purges_on_delete(tmp_path: Path) -> None:
    """Restarting ConversationOrchestrator resumes exact LangGraph state from SqliteSaver, and DELETE purges thread."""
    orch1, db, settings = build_test_orchestrator(tmp_path)
    phone = "919700112233"

    orch1.handle_message(IncomingMessage(phone_number=phone, text="Hi"))
    orch1.handle_message(IncomingMessage(phone_number=phone, button_id="lang_hinglish"))
    orch1.handle_message(IncomingMessage(phone_number=phone, button_id="aadhaar_yes"))
    orch1.handle_message(IncomingMessage(phone_number=phone, button_id="bank_yes"))
    orch1.handle_message(IncomingMessage(phone_number=phone, button_id="consent_yes"))
    orch1.runner.close()

    # Instantiate a brand-new ConversationOrchestrator pointing at the SAME checkpoint DB!
    orch2 = ConversationOrchestrator(db=db, settings=settings, rag=orch1.runner.rag)
    r_doubt = orch2.handle_message(IncomingMessage(phone_number=phone, text="Do delivery partners need GST under 20 lakh?"))
    assert r_doubt.intent == "TAX_DOUBT"
    # Resumed exact Stage 2 state from SqliteSaver across restart!
    assert r_doubt.state == FSMState.STATE_DOCUMENT_OR_CHAT_INTAKE.value
    assert "Wapas Step 2" in r_doubt.text

    # Verify Mermaid diagram renders cleanly
    mermaid = orch2.get_mermaid_diagram()
    assert "gemini_brain_node" in mermaid
    assert "deterministic_tools_node" in mermaid
    assert "rag_doubt_node" in mermaid

    # DELETE MY DATA must purge the SqliteSaver checkpoint thread completely!
    r_del = orch2.handle_message(IncomingMessage(phone_number=phone, text="DELETE MY DATA"))
    assert r_del.intent == "DELETE_DATA"

    conn = sqlite3.connect(settings.checkpoint_db_path)
    remaining = conn.execute("SELECT COUNT(*) FROM checkpoints WHERE thread_id = ?", (phone,)).fetchone()[0]
    conn.close()
    assert remaining == 0
    orch2.runner.close()
