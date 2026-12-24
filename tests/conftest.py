"""Shared pytest fixtures for TaxSaathi unit and integration tests."""

from pathlib import Path

from taxsaathi.config import Settings
from taxsaathi.db.database import Database
from taxsaathi.fsm.orchestrator import ConversationOrchestrator
from taxsaathi.rag.embeddings import EmbeddingProvider
from taxsaathi.rag.indexer import KnowledgeBaseIndexer
from taxsaathi.rag.retriever import TaxKnowledgeRAG


def build_test_orchestrator(tmp_path: Path, eri_mode: str = "json_export") -> tuple[ConversationOrchestrator, Database, Settings]:
    kb_dir = Path(__file__).resolve().parents[1] / "knowledge_base" / "ay_2026_27"
    schema_path = Path(__file__).resolve().parents[1] / "schemas" / "ITR-4_2026_Main_V1.1.json"
    settings = Settings(
        eri_mode=eri_mode,
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        checkpoint_db_path=str(tmp_path / "checkpoints.db"),
        vector_db_path=str(tmp_path / "rag.db"),
        exports_dir=str(tmp_path / "exports"),
        knowledge_base_dir=str(kb_dir),
        schema_path=str(schema_path),
        gemini_api_key="",
        whatsapp_verify_token="test-verify-token",
        whatsapp_app_secret="test-app-secret",
    )
    settings.ensure_dirs()
    db = Database(settings.database_url)
    db.create_tables()

    embedder = EmbeddingProvider(settings=settings, force_offline=True)
    KnowledgeBaseIndexer(db_path=settings.vector_db_path, kb_dir=kb_dir, embedder=embedder, settings=settings).rebuild()
    rag = TaxKnowledgeRAG(db_path=settings.vector_db_path, kb_dir=kb_dir, embedder=embedder, settings=settings)
    return ConversationOrchestrator(db=db, settings=settings, rag=rag), db, settings
