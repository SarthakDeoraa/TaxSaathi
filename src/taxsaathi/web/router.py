"""Web routes for Local WhatsApp Simulator, CA/Admin Review Dashboard, and Signed Export Downloads."""

from __future__ import annotations

import base64
import json
import secrets
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from taxsaathi.db.models import EscalationCase, ExportRecord, UserSession
from taxsaathi.fsm.orchestrator import IncomingMessage
from taxsaathi.transport.privacy import mask_phone
from taxsaathi.transport.webhook_router import resolve_request_base_url

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

web_router = APIRouter(tags=["Dashboard & Simulator"])


def require_dashboard_auth(request: Request) -> None:
    """Enforce HTTP Basic Auth on /dashboard when DASHBOARD_PASSWORD is set in .env."""
    settings = request.app.state.settings
    expected_pw = settings.dashboard_password.strip()
    if not expected_pw:
        return  # Frictionless local dev when DASHBOARD_PASSWORD is empty

    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Basic "):
        try:
            decoded = base64.b64decode(auth_header[6:]).decode("utf-8")
            user, _, pw = decoded.partition(":")
            if secrets.compare_digest(user, settings.dashboard_username) and secrets.compare_digest(pw, expected_pw):
                return
        except Exception:
            pass

    raise HTTPException(
        status_code=401,
        detail="Dashboard authentication required",
        headers={"WWW-Authenticate": 'Basic realm="TaxSaathi CA Dashboard"'},
    )


@web_router.get("/", response_class=RedirectResponse)
def root_redirect() -> RedirectResponse:
    return RedirectResponse(url="/simulator")


@web_router.get("/simulator", response_class=HTMLResponse)
def simulator_page(request: Request) -> HTMLResponse:
    settings = request.app.state.settings
    return templates.TemplateResponse(
        request=request,
        name="simulator.html",
        context={
            "eri_mode": settings.eri_mode,
            "default_phone": "919876543210",
        },
    )


@web_router.post("/simulator/send")
async def simulator_send(
    request: Request,
    phone_number: Annotated[str, Form()] = "919876543210",
    text: Annotated[str, Form()] = "",
    button_id: Annotated[str, Form()] = "",
    file: Annotated[UploadFile | None, File()] = None,
) -> JSONResponse:
    orchestrator = request.app.state.orchestrator
    media_bytes = None
    media_mime = None
    media_filename = None

    if file is not None and file.filename:
        media_bytes = await file.read()
        media_mime = file.content_type or "application/pdf"
        media_filename = file.filename

    reply = orchestrator.handle_message(
        IncomingMessage(
            phone_number=phone_number,
            text=text,
            button_id=button_id or None,
            media_bytes=media_bytes,
            media_mime_type=media_mime,
            media_filename=media_filename,
            request_base_url=resolve_request_base_url(request),
        )
    )
    return JSONResponse(
        {
            "text": reply.text,
            "state": reply.state,
            "sub_step": reply.sub_step,
            "intent": reply.intent,
            "buttons": [{"id": b.id, "title": b.title} for b in reply.buttons],
            "json_download_url": reply.json_download_url,
            "pdf_download_url": reply.pdf_download_url,
            "metadata": reply.metadata,
        }
    )


@web_router.get("/dashboard", response_class=HTMLResponse, dependencies=[Depends(require_dashboard_auth)])
def admin_dashboard(request: Request) -> HTMLResponse:
    db = request.app.state.db
    settings = request.app.state.settings

    with db.session() as db_sess:
        raw_sessions = db_sess.query(UserSession).order_by(UserSession.updated_at.desc()).limit(50).all()
        sessions_view: list[dict[str, Any]] = []
        for s in raw_sessions:
            data = json.loads(s.data_json or "{}")
            sessions_view.append(
                {
                    "phone_masked": mask_phone(s.phone_number),
                    "state": s.state,
                    "sub_step": s.sub_step,
                    "language": s.language,
                    "platform": data.get("platform_name", "-"),
                    "gross": data.get("digital_gross_receipts", 0),
                    "tds": data.get("total_tds_deducted", 0),
                    "updated_at": s.updated_at.strftime("%Y-%m-%d %H:%M") if s.updated_at else "-",
                }
            )

        escalations = db_sess.query(EscalationCase).order_by(EscalationCase.created_at.desc()).limit(50).all()
        raw_exports = db_sess.query(ExportRecord).order_by(ExportRecord.created_at.desc()).limit(50).all()
        exports_view = [
            {
                "phone_masked": e.phone_masked,
                "pan_masked": e.pan_masked,
                "assessment_year": e.assessment_year,
                "eri_mode": e.eri_mode,
                "refund_due": e.refund_due,
                "acknowledgement_no": e.acknowledgement_no,
                "download_url": (
                    f"/api/v1/exports/{e.token}/{Path(e.json_path).name}"
                    if e.token and e.json_path and Path(e.json_path).exists()
                    else None
                ),
            }
            for e in raw_exports
        ]

    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "eri_mode": settings.eri_mode,
            "sessions": sessions_view,
            "escalations": escalations,
            "exports": exports_view,
        },
    )


@web_router.post("/dashboard/escalations/{case_id}/resolve", dependencies=[Depends(require_dashboard_auth)])
def resolve_escalation(
    request: Request,
    case_id: int,
    resolution_note: Annotated[str, Form()] = "Reviewed by CA",
) -> RedirectResponse:
    db = request.app.state.db
    with db.session() as db_sess:
        case = db_sess.get(EscalationCase, case_id)
        if not case:
            raise HTTPException(status_code=404, detail="Escalation case not found")
        case.status = "RESOLVED"
        case.resolution_note = resolution_note.strip()
    return RedirectResponse(url="/dashboard", status_code=303)


@web_router.get("/api/v1/exports/{token}/{filename}")
def download_signed_export(request: Request, token: str, filename: str) -> FileResponse:
    """Serve HMAC-signed ITR-4 JSON (application/json) or Handoff/ITR-V PDF (application/pdf)."""
    settings = request.app.state.settings
    serializer = URLSafeTimedSerializer(settings.export_signing_secret, salt="taxsaathi-export")
    try:
        payload = serializer.loads(token, max_age=settings.export_link_ttl_seconds)
    except SignatureExpired as exc:
        raise HTTPException(status_code=410, detail="Export link expired") from exc
    except BadSignature as exc:
        raise HTTPException(status_code=403, detail="Invalid export token") from exc

    expected_file = payload.get("fid", "")
    if expected_file != filename or "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=403, detail="Filename mismatch")

    file_path = Path(settings.exports_dir) / expected_file
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Export file not found (may have been deleted)")

    media_type = "application/json" if filename.endswith(".json") else "application/pdf"
    return FileResponse(
        path=str(file_path),
        media_type=media_type,
        filename=filename,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
