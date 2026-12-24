"""Meta WhatsApp Cloud API Webhook Router (GET handshake, HMAC-SHA256, wamid dedup, async BackgroundTasks)."""

from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from taxsaathi.db.models import ProcessedWebhook
from taxsaathi.fsm.orchestrator import IncomingMessage

logger = logging.getLogger(__name__)

webhook_router = APIRouter(tags=["WhatsApp Webhook"])


def verify_meta_signature(raw_body: bytes, signature_header: str | None, app_secret: str) -> bool:
    """Verify X-Hub-Signature-256 HMAC-SHA256 over raw request bytes."""
    if not app_secret:
        return True  # Allow local unsigned testing only when WHATSAPP_APP_SECRET is empty
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature_header, expected)


def resolve_request_base_url(request: Request) -> str:
    """Resolve live public base URL from Cloudflare/Render proxy headers or request.base_url."""
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip()
    if host:
        return f"{proto}://{host}".rstrip("/")
    return str(request.base_url).rstrip("/")


async def _process_single_whatsapp_message(
    app_state: Any,
    msg: dict[str, Any],
    request_base_url: str,
) -> None:
    """Process media download, FSM/RAG orchestration, and reply delivery asynchronously."""
    orchestrator = app_state.orchestrator
    wa_client = app_state.whatsapp_client

    sender = msg.get("from", "")
    wamid = msg.get("id", "")
    msg_type = msg.get("type", "text")
    text = ""
    button_id = None
    media_bytes = None
    media_mime = None
    media_filename = None

    try:
        # Immediately show blue-ticks + "typing..." indicator while Gemini/PDF work runs
        if wamid:
            await wa_client.mark_as_read_and_typing(wamid)

        if msg_type == "text":
            text = msg.get("text", {}).get("body", "")
        elif msg_type == "interactive":
            interactive = msg.get("interactive", {})
            if interactive.get("type") == "button_reply":
                button_id = interactive.get("button_reply", {}).get("id")
                text = interactive.get("button_reply", {}).get("title", "")
            elif interactive.get("type") == "list_reply":
                button_id = interactive.get("list_reply", {}).get("id")
                text = interactive.get("list_reply", {}).get("title", "")
        elif msg_type in {"document", "image", "audio"}:
            media_obj = msg.get(msg_type, {})
            media_id = media_obj.get("id")
            media_filename = media_obj.get("filename")
            if media_id:
                downloaded = await wa_client.download_media(media_id)
                if downloaded:
                    media_bytes, media_mime = downloaded

        reply = orchestrator.handle_message(
            IncomingMessage(
                phone_number=sender,
                text=text,
                button_id=button_id,
                media_bytes=media_bytes,
                media_mime_type=media_mime,
                media_filename=media_filename,
                request_base_url=request_base_url,
            )
        )
        await wa_client.send_bot_reply(to=sender, reply=reply)
    except Exception:
        logger.exception("Failed background processing for WhatsApp sender=%s", sender[-4:])
        await wa_client.send_plain_text(
            to=sender,
            body=(
                "TaxSaathi Update\n"
                "Abhi chhota technical issue aa gaya hai. Please apna last message ek baar phir bhej dijiye."
            ),
        )


@webhook_router.get("/webhook", response_class=PlainTextResponse)
def verify_webhook(
    request: Request,
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
) -> PlainTextResponse:
    settings = request.app.state.settings
    if hub_mode == "subscribe" and hub_verify_token == settings.whatsapp_verify_token and hub_challenge:
        return PlainTextResponse(content=hub_challenge, status_code=200)
    raise HTTPException(status_code=403, detail="Webhook verification failed")


@webhook_router.post("/webhook")
async def receive_webhook(request: Request, background_tasks: BackgroundTasks) -> dict[str, Any]:
    """Acknowledge Meta immediately (<50ms) and offload AI/media processing to BackgroundTasks."""
    settings = request.app.state.settings
    raw_body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256")

    if not verify_meta_signature(raw_body, signature, settings.whatsapp_app_secret):
        raise HTTPException(status_code=403, detail="Invalid X-Hub-Signature-256 signature")

    payload = await request.json()
    db = request.app.state.db
    request_base_url = resolve_request_base_url(request)

    queued_count = 0
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for msg in value.get("messages", []):
                wamid = msg.get("id", "")
                if wamid:
                    with db.session() as db_sess:
                        if db_sess.get(ProcessedWebhook, wamid) is not None:
                            logger.info("Ignoring duplicate webhook wamid=%s", wamid)
                            continue
                        db_sess.add(ProcessedWebhook(wamid=wamid))

                background_tasks.add_task(
                    _process_single_whatsapp_message,
                    request.app.state,
                    msg,
                    request_base_url,
                )
                queued_count += 1

    return {"status": "EVENT_RECEIVED", "processed": queued_count}
