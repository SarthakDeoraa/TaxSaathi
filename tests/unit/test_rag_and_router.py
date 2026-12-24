"""Unit tests for curated AY 2026-27 RAG (sqlite-vec + FTS5) and Pre-FSM Intent Router."""

from pathlib import Path

from taxsaathi.ai.intent_router import IntentRouter, MessageIntent
from taxsaathi.rag.embeddings import EmbeddingProvider
from taxsaathi.rag.indexer import KnowledgeBaseIndexer
from taxsaathi.rag.retriever import TaxKnowledgeRAG


def _build_test_rag(tmp_path: Path) -> TaxKnowledgeRAG:
    db_path = tmp_path / "test_rag.db"
    kb_dir = Path(__file__).resolve().parents[2] / "knowledge_base" / "ay_2026_27"
    embedder = EmbeddingProvider(force_offline=True)
    count = KnowledgeBaseIndexer(db_path=db_path, kb_dir=kb_dir, embedder=embedder).rebuild()
    assert count >= 10
    return TaxKnowledgeRAG(db_path=db_path, kb_dir=kb_dir, embedder=embedder, llm_client=None)


def test_rag_retrieves_206aa_and_gst_and_prior_year_rules(tmp_path: Path) -> None:
    rag = _build_test_rag(tmp_path)

    ans_206aa = rag.answer_doubt("Why did Swiggy cut 20% TDS instead of 1%?")
    assert ans_206aa.answered is True
    assert ans_206aa.escalate_to_ca is False
    assert "194c-vs-206aa.md" in ans_206aa.sources

    ans_gst = rag.answer_doubt("Do delivery partners need GST registration under 20 lakh?")
    assert ans_gst.answered is True
    assert "gst-20lakh-rule.md" in ans_gst.sources

    ans_expenses = rag.answer_doubt("Can I deduct petrol and bike servicing expenses in ITR-4 or ITR-3?")
    assert ans_expenses.answered is True
    assert "itr4-vs-itr3-expenses.md" in ans_expenses.sources

    ans_prior = rag.answer_doubt("Can I use ITR-U or 119(2)(b) condonation for old previous year refund?")
    assert ans_prior.answered is True
    assert "prior-year-refund-119-2b.md" in ans_prior.sources


def test_rag_graceful_abstention_on_out_of_corpus_doubt(tmp_path: Path) -> None:
    rag = _build_test_rag(tmp_path)
    ans = rag.answer_doubt("How is cryptocurrency staking taxed in Singapore offshore trusts?")
    assert ans.answered is False
    assert ans.escalate_to_ca is True
    assert ans.sources == []


def test_intent_router_classifications() -> None:
    router = IntentRouter(llm_client=None)

    assert router.classify("DELETE MY DATA", "STATE_DOCUMENT_OR_CHAT_INTAKE").intent == MessageIntent.DELETE_DATA
    assert router.classify("Swiggy ne 20% TDS kyun kaata?", "STATE_DOCUMENT_OR_CHAT_INTAKE").intent == MessageIntent.TAX_DOUBT
    assert router.classify("Do I need GST?", "STATE_CONFIRM_DETAILS_AND_CALC").intent == MessageIntent.TAX_DOUBT
    assert router.classify("Who won the IPL cricket match?", "STATE_CONFIRM_DETAILS_AND_CALC").intent == MessageIntent.OUT_OF_SCOPE
    assert router.classify("ABCDE1234F", "STATE_CONFIRM_DETAILS_AND_CALC").intent == MessageIntent.FLOW_INPUT
    assert router.classify("btn_yes", "STATE_READINESS_AND_CONSENT", is_button_reply=True).intent == MessageIntent.FLOW_INPUT
