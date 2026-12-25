"""Voice note transcription via native Gemini multimodal audio (single GEMINI_API_KEY)."""

from __future__ import annotations

import logging
from pathlib import Path

from taxsaathi.config import Settings, get_settings

logger = logging.getLogger(__name__)

EXT_TO_MIME = {
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
    ".aac": "audio/aac",
}


class AudioTranscriber:
    """Transcribes WhatsApp voice notes (.ogg/.opus/.mp3/.m4a) using Gemini multimodal input."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._gemini_client = None

    def _get_gemini(self):
        if self._gemini_client is None and self.settings.gemini_api_key:
            from google import genai

            self._gemini_client = genai.Client(api_key=self.settings.gemini_api_key)
        return self._gemini_client

    def transcribe(
        self,
        audio_bytes: bytes,
        filename: str = "voice.ogg",
        mime_type: str | None = None,
    ) -> str | None:
        """Transcribe audio bytes using Gemini (supports English, Hindi, Hinglish, and Indian languages)."""
        if not self.settings.gemini_api_key:
            return None

        resolved_mime = mime_type or EXT_TO_MIME.get(Path(filename).suffix.lower(), "audio/ogg")
        # Normalize WhatsApp's "audio/ogg; codecs=opus" header
        resolved_mime = resolved_mime.split(";")[0].strip()

        try:
            from google.genai import types

            client = self._get_gemini()
            resp = client.models.generate_content(
                model=self.settings.gemini_model,
                contents=[
                    types.Part.from_bytes(data=audio_bytes, mime_type=resolved_mime),
                    (
                        "Transcribe this WhatsApp voice note accurately. "
                        "If spoken in Hindi/Hinglish or an Indian language, return a clean verbatim transcript. "
                        "Return ONLY the transcript text with no extra commentary."
                    ),
                ],
                config=types.GenerateContentConfig(temperature=0.0),
            )
            if resp.text:
                return resp.text.strip()
        except Exception as exc:
            logger.warning("Gemini audio transcription failed: %s", exc)
        return None
