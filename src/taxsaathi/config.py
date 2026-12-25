"""Application configuration loaded from environment variables."""

import logging
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

_INSECURE_SIGNING_DEFAULTS = {
    "",
    "dev-insecure-signing-secret-change-me",
    "change-me-in-production-dev-secret",
}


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
    allow_unsigned_webhooks: bool = False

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
    allowed_host_suffixes: tuple[str, ...] = (
        "localhost",
        "127.0.0.1",
        "testserver",
        ".trycloudflare.com",
        ".onrender.com",
    )

    # Admin / Simulator security & upload/rate limits
    dashboard_username: str = "admin"
    dashboard_password: str = ""
    enable_simulator: bool = True
    max_upload_bytes: int = 10 * 1024 * 1024  # 10 MB max for PDFs, images, audio
    rate_limit_per_minute: int = 45

    # RAG thresholds
    rag_min_confidence: float = 0.35
    rag_top_k: int = 3

    def model_post_init(self, __context: object) -> None:
        if self.export_signing_secret.strip() in _INSECURE_SIGNING_DEFAULTS:
            self.export_signing_secret = secrets.token_urlsafe(32)
            logger.warning(
                "EXPORT_SIGNING_SECRET was unset or using a public placeholder; "
                "generated an ephemeral 32-byte signing key for this process."
            )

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
