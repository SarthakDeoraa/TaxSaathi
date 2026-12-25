"""Meta WhatsApp Cloud API client with strict Quick Reply / List payload builders and media download."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import httpx

from taxsaathi.config import Settings, get_settings
from taxsaathi.fsm.messages import QuickReplyButton

if TYPE_CHECKING:
    from taxsaathi.fsm.orchestrator import BotReply

logger = logging.getLogger(__name__)

META_MEDIA_HOST_SUFFIXES = (".fbsbx.com", ".fbcdn.net", ".whatsapp.net", ".facebook.com")


def is_allowed_meta_media_url(url: str) -> bool:
    """Verify media download URL is HTTPS and hosted on an official Meta CDN domain."""
    parsed = urlparse(url)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    return any(host.endswith(suffix) and len(host) > len(suffix) for suffix in META_MEDIA_HOST_SUFFIXES)


class WhatsAppCloudClient:
    """Sends WhatsApp messages/documents and downloads incoming voice/PDF/image media."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._http_client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=20.0)
        return self._http_client

    async def aclose(self) -> None:
        if self._http_client is not None and not self._http_client.is_closed:
            await self._http_client.aclose()
            self._http_client = None

    @property
    def is_configured(self) -> bool:
        return bool(self.settings.whatsapp_token and self.settings.whatsapp_phone_number_id)

    @property
    def _messages_url(self) -> str:
        return (
            f"https://graph.facebook.com/{self.settings.whatsapp_api_version}/"
            f"{self.settings.whatsapp_phone_number_id}/messages"
        )

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.settings.whatsapp_token}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def build_message_payload(to: str, body: str, buttons: list[QuickReplyButton] | None = None) -> dict[str, Any]:
        """Build a compliant Meta Cloud API payload (Quick Reply <=3 buttons/20ch, or List Message if >3)."""
        if not buttons:
            return {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": to,
                "type": "text",
                "text": {"preview_url": False, "body": body[:4096]},
            }

        if len(buttons) <= 3:
            return {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": to,
                "type": "interactive",
                "interactive": {
                    "type": "button",
                    "body": {"text": body[:1024]},
                    "action": {
                        "buttons": [
                            {
                                "type": "reply",
                                "reply": {"id": b.id[:256], "title": b.title[:20]},
                            }
                            for b in buttons
                        ]
                    },
                },
            }

        # Automatically switch to WhatsApp Interactive List Message when >3 options exist
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "interactive",
            "interactive": {
                "type": "list",
                "body": {"text": body[:1024]},
                "action": {
                    "button": "Select Option",
                    "sections": [
                        {
                            "title": "Options",
                            "rows": [{"id": b.id[:200], "title": b.title[:24]} for b in buttons[:10]],
                        }
                    ],
                },
            },
        }

    @staticmethod
    def build_document_payload(to: str, link: str, filename: str, caption: str = "") -> dict[str, Any]:
        """Build a Meta Cloud API document payload (PDF/TXT — note Meta rejects application/json)."""
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "document",
            "document": {
                "link": link,
                "filename": filename,
                "caption": caption[:1024],
            },
        }

    async def mark_as_read_and_typing(self, message_id: str) -> None:
        """Mark incoming message read (blue ticks) and show WhatsApp typing indicator during AI work."""
        if not self.is_configured or not message_id:
            return
        payload = {
            "messaging_product": "whatsapp",
            "status": "read",
            "message_id": message_id,
            "typing_indicator": {"type": "text"},
        }
        try:
            client = self._get_client()
            await client.post(self._messages_url, headers=self._headers, json=payload, timeout=8.0)
        except Exception as exc:
            logger.debug("WhatsApp typing indicator skipped: %s", exc)

    async def send_plain_text(self, to: str, body: str) -> None:
        """Send a plain fallback text message (e.g., if background processing fails)."""
        if not self.is_configured or not to:
            return
        payload = self.build_message_payload(to=to, body=body, buttons=None)
        try:
            client = self._get_client()
            await client.post(self._messages_url, headers=self._headers, json=payload, timeout=10.0)
        except Exception as exc:
            logger.error("WhatsApp fallback send failed: %s", exc)

    async def send_bot_reply(self, to: str, reply: BotReply) -> None:
        """Send the primary text/button message and optional PDF handoff attachment."""
        if not self.is_configured:
            logger.info("WhatsApp credentials not configured; skipping live send to %s", to[-4:])
            return

        payload = self.build_message_payload(to=to, body=reply.text, buttons=reply.buttons)
        client = self._get_client()
        resp = await client.post(self._messages_url, headers=self._headers, json=payload, timeout=15.0)
        if resp.status_code >= 400:
            logger.error("WhatsApp send failed (%s): %s", resp.status_code, resp.text)

        # Send native PDF attachment (Summary + 5-Step Handoff PDF or Mock ITR-V PDF)
        if reply.document_url and reply.document_filename and reply.document_filename.endswith(".pdf"):
            doc_payload = self.build_document_payload(
                to=to,
                link=reply.document_url,
                filename=reply.document_filename,
                caption="TaxSaathi ITR-4 Summary & 5-Step Portal Handoff Guide",
            )
            doc_resp = await client.post(self._messages_url, headers=self._headers, json=doc_payload, timeout=15.0)
            if doc_resp.status_code >= 400:
                logger.error("WhatsApp PDF send failed (%s): %s", doc_resp.status_code, doc_resp.text)

    async def download_media(self, media_id: str) -> tuple[bytes, str] | None:
        """Fetch media URL from Meta Graph API and download binary content with size & host checks."""
        if not self.is_configured:
            return None
        meta_url = f"https://graph.facebook.com/{self.settings.whatsapp_api_version}/{media_id}"
        headers = {"Authorization": f"Bearer {self.settings.whatsapp_token}"}
        max_bytes = self.settings.max_upload_bytes
        client = self._get_client()

        info_resp = await client.get(meta_url, headers=headers, timeout=15.0)
        info_resp.raise_for_status()
        info = info_resp.json()
        dl_url = info.get("url")
        mime = info.get("mime_type", "application/octet-stream")
        if not dl_url or not is_allowed_meta_media_url(dl_url):
            logger.warning("Rejected unexpected media download URL for media_id=%s", media_id)
            return None

        buf = bytearray()
        async with client.stream("GET", dl_url, headers=headers, timeout=20.0) as file_resp:
            file_resp.raise_for_status()
            async for chunk in file_resp.aiter_bytes():
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    logger.warning("Aborted WhatsApp media download >%d bytes for media_id=%s", max_bytes, media_id)
                    return None
        return bytes(buf), mime
