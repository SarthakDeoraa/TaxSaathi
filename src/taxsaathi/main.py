"""FastAPI application factory for TaxSaathi."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import text

from taxsaathi.config import Settings, get_settings
from taxsaathi.db.database import Database
from taxsaathi.eri.json_export_adapter import purge_expired_exports
from taxsaathi.eri.mock_eri_router import mock_eri_router
from taxsaathi.fsm.orchestrator import ConversationOrchestrator
from taxsaathi.transport.webhook_router import webhook_router
from taxsaathi.transport.whatsapp_client import WhatsAppCloudClient
from taxsaathi.web.router import web_router


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    cfg.ensure_dirs()
    purge_expired_exports(cfg.exports_dir, cfg.export_link_ttl_seconds)

    db = Database(cfg.database_url)
    db.create_tables()

    orchestrator = ConversationOrchestrator(db=db, settings=cfg)
    wa_client = WhatsAppCloudClient(settings=cfg)

    app = FastAPI(
        title="TaxSaathi — Gig-Worker ITR-4 WhatsApp Assistant",
        version="0.1.0",
        description="Zero-OTP ITR-4 JSON generator, curated AY 2026-27 RAG, WhatsApp Cloud API webhook, and CA Dashboard.",
    )
    app.state.settings = cfg
    app.state.db = db
    app.state.orchestrator = orchestrator
    app.state.whatsapp_client = wa_client

    @app.get("/health")
    def health() -> JSONResponse:
        status_payload: dict[str, Any] = {
            "status": "ok",
            "version": "0.1.0",
            "orchestrator": "langgraph",
            "eri_mode": cfg.eri_mode,
            "db": "ok",
            "rag_chunks": 0,
            "rag_provider": "unknown",
        }
        try:
            with db.session() as db_sess:
                db_sess.execute(text("SELECT 1"))
        except Exception as exc:
            status_payload["status"] = "unhealthy"
            status_payload["db"] = f"error: {exc}"
            return JSONResponse(content=status_payload, status_code=503)

        try:
            vdb_path = Path(cfg.vector_db_path)
            if vdb_path.exists():
                conn = sqlite3.connect(str(vdb_path))
                status_payload["rag_chunks"] = int(conn.execute("SELECT COUNT(*) FROM kb_chunks").fetchone()[0])
                meta = dict(conn.execute("SELECT key, value FROM kb_meta").fetchall())
                status_payload["rag_provider"] = meta.get("provider", "unknown")
                conn.close()
        except Exception as exc:
            status_payload["status"] = "unhealthy"
            status_payload["rag_provider"] = f"error: {exc}"
            return JSONResponse(content=status_payload, status_code=503)

        return JSONResponse(content=status_payload, status_code=200)

    @app.get("/api/v1/graph/mermaid", response_class=PlainTextResponse)
    def graph_mermaid() -> PlainTextResponse:
        return PlainTextResponse(content=orchestrator.get_mermaid_diagram())

    app.include_router(webhook_router)
    app.include_router(web_router)
    app.include_router(mock_eri_router)
    return app


app = create_app()
