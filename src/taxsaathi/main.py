"""FastAPI application factory for TaxSaathi."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import text

from taxsaathi.config import Settings, get_settings
from taxsaathi.db.database import Database
from taxsaathi.eri.json_export_adapter import purge_expired_exports
from taxsaathi.eri.mock_eri_router import mock_eri_router
from taxsaathi.fsm.orchestrator import ConversationOrchestrator
from taxsaathi.transport.webhook_router import webhook_router
from taxsaathi.transport.whatsapp_client import WhatsAppCloudClient
from taxsaathi.web.router import require_dashboard_auth, web_router

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    cfg.ensure_dirs()
    purge_expired_exports(cfg.exports_dir, cfg.export_link_ttl_seconds)

    db = Database(cfg.database_url)
    db.create_tables()

    orchestrator = ConversationOrchestrator(db=db, settings=cfg)
    wa_client = WhatsAppCloudClient(settings=cfg)

    async def _periodic_cleanup_loop() -> None:
        while True:
            await asyncio.sleep(1800)  # Sweep every 30 minutes
            try:
                purge_expired_exports(cfg.exports_dir, cfg.export_link_ttl_seconds)
                orchestrator.runner.media_store.purge_expired()
            except Exception as exc:
                logger.warning("Periodic TTL cleanup skipped: %s", exc)

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        sweeper = asyncio.create_task(_periodic_cleanup_loop())
        try:
            yield
        finally:
            sweeper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sweeper
            await wa_client.aclose()
            orchestrator.runner.close()
            db.engine.dispose()

    app = FastAPI(
        title="TaxSaathi — Gig-Worker ITR-4 WhatsApp Assistant",
        version="0.1.0",
        description="Zero-OTP ITR-4 JSON generator, curated AY 2026-27 RAG, WhatsApp Cloud API webhook, and CA Dashboard.",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db = db
    app.state.orchestrator = orchestrator
    app.state.whatsapp_client = wa_client

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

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

    @app.get(
        "/api/v1/graph/mermaid",
        response_class=PlainTextResponse,
        dependencies=[Depends(require_dashboard_auth)],
    )
    def graph_mermaid() -> PlainTextResponse:
        return PlainTextResponse(content=orchestrator.get_mermaid_diagram())

    app.include_router(webhook_router)
    app.include_router(web_router)
    if cfg.eri_mode == "mock":
        app.include_router(mock_eri_router)
    return app


class _LazyASGIApp:
    """Defer create_app() until first ASGI call so importing taxsaathi.main has zero filesystem side effects."""

    def __init__(self) -> None:
        self._app: FastAPI | None = None

    def _ensure(self) -> FastAPI:
        if self._app is None:
            self._app = create_app()
        return self._app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        await self._ensure()(scope, receive, send)


app = _LazyASGIApp()
