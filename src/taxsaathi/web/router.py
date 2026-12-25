"""Web routes for Local WhatsApp Simulator, CA/Admin Review Dashboard, and Signed Export Downloads."""

from __future__ import annotations

import asyncio
import base64
import json
import secrets
import threading
import time
from collections import OrderedDict, deque
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from taxsaathi.db.models import EscalationCase, ExportRecord, UserSession
from taxsaathi.fsm.orchestrator import IncomingMessage
from taxsaathi.transport.privacy import mask_phone
from taxsaathi.transport.webhook_router import resolve_request_base_url

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

web_router = APIRouter(tags=["Dashboard & Simulator"])


class SlidingWindowRateLimiter:
    """Bounded in-memory per-IP sliding-window rate limiter."""

    def __init__(self, max_keys: int = 2048) -> None:
        self._max_keys = max_keys
        self._lock = threading.Lock()
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()

    def allow(self, key: str, limit: int, window_seconds: float = 60.0) -> bool:
        if limit <= 0:
            return True
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self._max_keys:
                    self._buckets.popitem(last=False)
                bucket = deque()
                self._buckets[key] = bucket
            else:
                self._buckets.move_to_end(key)

            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                return False
            bucket.append(now)
            return True


_simulator_limiter = SlidingWindowRateLimiter()


def require_dashboard_auth(request: Request) -> None:
    """Enforce HTTP Basic Auth on admin/simulator endpoints when DASHBOARD_PASSWORD is set."""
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


def require_simulator_enabled(request: Request) -> None:
    """Disable browser simulator endpoints when ENABLE_SIMULATOR=false."""
    if not request.app.state.settings.enable_simulator:
        raise HTTPException(status_code=404, detail="Simulator is disabled in this environment")


def verify_same_origin(request: Request) -> None:
    """Basic CSRF Origin/Referer check for state-changing dashboard form POSTs."""
    origin_or_ref = request.headers.get("origin") or request.headers.get("referer")
    if not origin_or_ref:
        return
    parsed = urlparse(origin_or_ref)
    source_host = (parsed.netloc or "").lower()
    expected_hosts = {
        (request.headers.get("x-forwarded-host") or "").split(",")[0].strip().lower(),
        (request.headers.get("host") or "").split(",")[0].strip().lower(),
        (request.url.netloc or "").lower(),
    }
    pub = request.app.state.settings.public_base_url.strip()
    if pub:
        expected_hosts.add(urlparse(pub).netloc.lower())
    expected_hosts.discard("")
    if source_host and expected_hosts and source_host not in expected_hosts:
        raise HTTPException(status_code=403, detail="Cross-origin dashboard POST rejected")


@web_router.get("/")
def root_redirect(request: Request) -> Response:
    if not request.app.state.settings.enable_simulator:
        return JSONResponse({"service": "TaxSaathi", "status": "ok", "dashboard": "/dashboard"})
    return RedirectResponse(url="/simulator")


@web_router.get(
    "/simulator",
    response_class=HTMLResponse,
    dependencies=[Depends(require_simulator_enabled), Depends(require_dashboard_auth)],
)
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


@web_router.post(
    "/simulator/send",
    dependencies=[Depends(require_simulator_enabled), Depends(require_dashboard_auth)],
)
async def simulator_send(
    request: Request,
    phone_number: Annotated[str, Form()] = "919876543210",
    text: Annotated[str, Form()] = "",
    button_id: Annotated[str, Form()] = "",
    file: Annotated[UploadFile | None, File()] = None,
) -> JSONResponse:
    settings = request.app.state.settings
    client_ip = (
        (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )
    if not _simulator_limiter.allow(client_ip, settings.rate_limit_per_minute):
        raise HTTPException(status_code=429, detail="Too many simulator requests; please wait a moment")

    orchestrator = request.app.state.orchestrator
    media_bytes = None
    media_mime = None
    media_filename = None

    if file is not None and file.filename:
        max_bytes = settings.max_upload_bytes
        chunk = await file.read(max_bytes + 1)
        if len(chunk) > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB",
            )
        media_bytes = chunk
        media_mime = file.content_type or "application/pdf"
        media_filename = file.filename

    reply = await asyncio.to_thread(
        orchestrator.handle_message,
        IncomingMessage(
            phone_number=phone_number,
            text=text,
            button_id=button_id or None,
            media_bytes=media_bytes,
            media_mime_type=media_mime,
            media_filename=media_filename,
            request_base_url=resolve_request_base_url(request),
        ),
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

    resp = templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "eri_mode": settings.eri_mode,
            "sessions": sessions_view,
            "escalations": escalations,
            "exports": exports_view,
        },
    )
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


@web_router.post(
    "/dashboard/escalations/{case_id}/resolve",
    dependencies=[Depends(require_dashboard_auth), Depends(verify_same_origin)],
)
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
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
        },
    )
