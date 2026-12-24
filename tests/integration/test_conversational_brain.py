"""Integration tests for the live Gemini Conversational Brain <-> Deterministic Tool Loop."""

from pathlib import Path
from typing import Any

from conftest import build_test_orchestrator

from taxsaathi.ai.llm_client import BrainTurnResult, LLMClient
from taxsaathi.db.models import EscalationCase
from taxsaathi.fsm.orchestrator import ConversationOrchestrator, IncomingMessage


class FakeBrainLLM(LLMClient):
    """Deterministic fake Gemini Brain that replays planned tool-call turns."""

    def __init__(self, scripted_turns: list[BrainTurnResult]) -> None:
        super().__init__()
        self._turns = list(scripted_turns)

    @property
    def has_live_provider(self) -> bool:
        return True

    def call_brain_with_tools(
        self,
        system_prompt: str,
        contents: list[Any],
        tool_declarations: list[dict[str, Any]],
        temperature: float = 0.35,
        max_output_tokens: int = 420,
    ) -> BrainTurnResult | None:
        self.total_calls += 1
        return self._turns.pop(0)


def test_conversational_brain_tool_loop_validates_pan_computes_tax_and_generates_json(tmp_path: Path) -> None:
    _, db, settings = build_test_orchestrator(tmp_path)
    phone = "919811223344"

    fake_llm = FakeBrainLLM(
        [
            # Turn 1, Hop 0: Rider sends natural Hinglish -> Brain calls update_filing_profile + compute_tax_and_guardrails
            BrainTurnResult(
                tool_calls=[
                    {
                        "name": "update_filing_profile",
                        "args": {
                            "language": "hinglish",
                            "platform_name": "Swiggy",
                            "digital_gross_receipts": 400000,
                            "total_tds_deducted": 4000,
                            "pan": "BADPAN123",  # Intentionally invalid to test deterministic rejection!
                        },
                    },
                    {"name": "compute_tax_and_guardrails", "args": {}},
                ]
            ),
            # Turn 1, Hop 1: Brain receives deterministic refund=4000 + PAN error and replies naturally
            BrainTurnResult(
                text="Arre badhiya bhai! Swiggy ke ₹4,00,000 pe aapka tax ₹0 banta hai — matlab poora ₹4,000 TDS wapas milega! Bas apna sahi 10-character PAN dubara bhej do."
            ),
            # Turn 2, Hop 0: Rider asks out-of-corpus tax doubt -> Brain calls search_tax_knowledge_base
            BrainTurnResult(
                tool_calls=[
                    {
                        "name": "search_tax_knowledge_base",
                        "args": {"query": "ancestral farmland inheritance gift tax rules in France"},
                    }
                ]
            ),
            # Turn 2, Hop 1: Brain abstains warmly after tool escalates to CA dashboard
            BrainTurnResult(
                text="Bhai main sirf gig-worker ITR-4 mein expert hoon, isliye galat guess nahi karunga — maine yeh sawaal CA dashboard par flag kar diya hai!"
            ),
        ]
    )

    orch = ConversationOrchestrator(db=db, settings=settings, llm_client=fake_llm)

    # Turn 1: natural multi-slot Hinglish message
    r1 = orch.handle_message(
        IncomingMessage(phone_number=phone, text="Bhai Swiggy pe 4 lakh kamaya aur 4000 TDS kata, PAN BADPAN123 hai")
    )
    assert r1.metadata["mode"] == "gemini_brain"
    assert "update_filing_profile" in r1.metadata["tools_used"]
    assert "compute_tax_and_guardrails" in r1.metadata["tools_used"]
    assert "4,000" in r1.text
    # Lock-screen safety: Line 1 must NOT contain ₹4,00,000 (sanitizer prepends safe header!)
    assert "4,00,000" not in r1.text.splitlines()[0]

    # Invalid PAN MUST NOT have been stored in collected_data
    snapshot = orch.runner.graph.get_state({"configurable": {"thread_id": phone}}).values
    assert "pan" not in snapshot["collected_data"]
    assert snapshot["collected_data"]["digital_gross_receipts"] == 400000

    # Turn 2: out-of-corpus RAG abstention creates CA Dashboard escalation
    r2 = orch.handle_message(
        IncomingMessage(phone_number=phone, text="Wait yaar France mein ancestral farmland gift tax kaise lagta hai?")
    )
    assert r2.intent == "TAX_DOUBT"
    with db.session() as db_sess:
        esc = db_sess.query(EscalationCase).filter(EscalationCase.case_type == "TAX_DOUBT").first()
        assert esc is not None

    # Turn 3: DELETE MY DATA bypasses LLM completely (0 LLM calls!)
    calls_before = fake_llm.total_calls
    r3 = orch.handle_message(IncomingMessage(phone_number=phone, text="DELETE MY DATA"))
    assert r3.intent == "DELETE_DATA"
    assert fake_llm.total_calls == calls_before
    orch.runner.close()
