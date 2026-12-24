"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime configuration for TaxSaathi."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # AI provider (Gemini-only: chat, RAG embeddings, PDF/Vision, and voice notes)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_embedding_model: str = "gemini-embedding-001"

    # WhatsApp Cloud API
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = "taxsaathi-dev-verify-token"
    whatsapp_app_secret: str = ""
    whatsapp_api_version: str = "v22.0"

    # ERI mode
    eri_mode: Literal["json_export", "mock"] = "json_export"

    # Persistence & files
    database_url: str = "sqlite:///./data/taxsaathi.db"
    checkpoint_db_path: str = "./data/langgraph_checkpoints.db"
    vector_db_path: str = "./data/tax_knowledge.db"
    exports_dir: str = "./data/exports"
    knowledge_base_dir: str = "./knowledge_base/ay_2026_27"
    schema_path: str = "./schemas/ITR-4_2026_Main_V1.1.json"

    # Public URL & signed downloads (leave blank to auto-detect from incoming proxy/tunnel headers)
    public_base_url: str = ""
    export_signing_secret: str = "dev-insecure-signing-secret-change-me"
    export_link_ttl_seconds: int = 86400

    # Optional CA/Admin Dashboard HTTP Basic Auth (recommended when exposed publicly)
    dashboard_username: str = "admin"
    dashboard_password: str = ""

    # RAG thresholds
    rag_min_confidence: float = 0.35
    rag_top_k: int = 3

    def ensure_dirs(self) -> None:
        """Create local runtime directories if they do not exist."""
        Path(self.exports_dir).mkdir(parents=True, exist_ok=True)
        Path(self.vector_db_path).parent.mkdir(parents=True, exist_ok=True)
        if self.checkpoint_db_path and self.checkpoint_db_path != ":memory:":
            Path(self.checkpoint_db_path).parent.mkdir(parents=True, exist_ok=True)
        if self.database_url.startswith("sqlite:///"):
            db_file = self.database_url.removeprefix("sqlite:///")
            if db_file and db_file != ":memory:":
                Path(db_file).parent.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    return Settings()
