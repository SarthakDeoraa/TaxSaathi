"""AIS / Form 26AS PDF (including encrypted Indian tax PDFs) and payout screenshot extractor."""

from __future__ import annotations

import io
import json
import logging
import re
from typing import Any

from pydantic import BaseModel, Field
from pypdf import PdfReader, PdfWriter

from taxsaathi.config import Settings, get_settings
from taxsaathi.core.models import CBDT_TAN_PREFIXES, TAN_REGEX, TDSEntry, TDSSection

logger = logging.getLogger(__name__)

PAN_RE = re.compile(r"\b([A-Z]{5}[0-9]{4}[A-Z])\b")
TAN_RE = re.compile(rf"\b((?:{CBDT_TAN_PREFIXES})[A-Z][0-9]{{5}}[A-Z])\b")


class ExtractedDocumentData(BaseModel):
    source_type: str = "unknown"  # ais_26as_pdf | payout_summary | image_screenshot
    pan: str | None = None
    digital_gross_receipts: int = 0
    cash_gross_receipts: int = 0
    total_tds_deducted: int = 0
    tds_entries: list[TDSEntry] = Field(default_factory=list)
    platform_name: str | None = None
    needs_password: bool = False
    raw_notes: str = ""


def _build_candidate_passwords(
    explicit_password: str | None = None,
    pan: str | None = None,
    dob_iso: str | None = None,
) -> list[str]:
    """Generate standard Indian AIS (pan_lower+DDMMYYYY) and Form 26AS (DDMMYYYY) passwords."""
    candidates: list[str] = []
    if explicit_password:
        pw = explicit_password.strip()
        candidates.extend([pw, pw.lower(), pw.upper()])
    if dob_iso and re.match(r"^\d{4}-\d{2}-\d{2}$", dob_iso):
        yyyy, mm, dd = dob_iso.split("-")
        ddmmyyyy = f"{dd}{mm}{yyyy}"
        candidates.append(ddmmyyyy)
        if pan and len(pan) == 10:
            candidates.append(f"{pan.lower()}{ddmmyyyy}")
            candidates.append(f"{pan.upper()}{ddmmyyyy}")
    return list(dict.fromkeys(candidates))


def _unlock_pdf_if_encrypted(
    file_bytes: bytes,
    passwords: list[str],
) -> tuple[bytes | None, bool]:
    """Return (unlocked_pdf_bytes, was_encrypted). Returns (None, True) if still locked."""
    try:
        reader = PdfReader(io.BytesIO(file_bytes))
    except Exception:
        return file_bytes, False

    if not reader.is_encrypted:
        return file_bytes, False

    for pwd in passwords:
        try:
            if reader.decrypt(pwd) != 0:
                writer = PdfWriter()
                for page in reader.pages:
                    writer.add_page(page)
                buf = io.BytesIO()
                writer.write(buf)
                return buf.getvalue(), True
        except Exception:
            continue

    return None, True


class DocumentExtractor:
    """Extracts gross receipts and TDS entries from Form 26AS/AIS PDFs (encrypted or plain) and screenshots."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._gemini_client = None

    def _get_gemini(self):
        if self._gemini_client is None and self.settings.gemini_api_key:
            from google import genai

            self._gemini_client = genai.Client(api_key=self.settings.gemini_api_key)
        return self._gemini_client

    def extract(
        self,
        file_bytes: bytes,
        mime_type: str,
        filename: str = "document",
        *,
        password: str | None = None,
        known_pan: str | None = None,
        known_dob: str | None = None,
    ) -> ExtractedDocumentData:
        """Extract structured payout/TDS data from PDF or image bytes."""
        is_pdf = "pdf" in mime_type.lower() or filename.lower().endswith(".pdf")
        working_bytes = file_bytes

        if is_pdf:
            candidates = _build_candidate_passwords(password, known_pan, known_dob)
            unlocked, was_encrypted = _unlock_pdf_if_encrypted(file_bytes, candidates)
            if was_encrypted and unlocked is None:
                return ExtractedDocumentData(
                    source_type="ais_26as_pdf",
                    needs_password=True,
                    raw_notes=(
                        "PDF is password-protected (Indian AIS uses lowercase PAN + DDMMYYYY; "
                        "Form 26AS uses DDMMYYYY). Ask the rider for their PDF password or DOB."
                    ),
                )
            if unlocked is not None:
                working_bytes = unlocked

        # 1. Try Gemini Vision / Multimodal PDF extraction first when API key is configured
        if self.settings.gemini_api_key:
            gemini_result = self._extract_with_gemini(working_bytes, mime_type)
            if gemini_result is not None and (
                gemini_result.digital_gross_receipts > 0 or gemini_result.total_tds_deducted > 0
            ):
                return gemini_result

        # 2. Deterministic local PDF text parser fallback (works offline and in tests!)
        if is_pdf:
            return self._extract_pdf_text_deterministically(working_bytes)

        return ExtractedDocumentData(
            source_type="image_screenshot",
            raw_notes="Image uploaded without GEMINI_API_KEY configured; prompt rider for manual figures.",
        )

    def _extract_with_gemini(self, file_bytes: bytes, mime_type: str) -> ExtractedDocumentData | None:
        try:
            from google.genai import types

            client = self._get_gemini()
            prompt = (
                "Extract Indian gig-worker income & TDS details from this Form 26AS / AIS PDF or "
                "Swiggy/Zomato/Uber payout summary.\n"
                "Return ONLY a JSON object with keys:\n"
                '{"source_type": "ais_26as_pdf|payout_summary|image_screenshot", '
                '"pan": "ABCDE1234F or null", '
                '"platform_name": "Swiggy/Zomato/Uber or null", '
                '"digital_gross_receipts": integer_inr, '
                '"cash_gross_receipts": integer_inr, '
                '"total_tds_deducted": integer_inr, '
                '"tds_entries": [{"deductor_tan": "BLRB12345C", "deductor_name": "...", '
                '"section": "194C|194O|194J|194A|UNKNOWN", "gross_amount": int, "tds_deducted": int}]}'
            )
            resp = client.models.generate_content(
                model=self.settings.gemini_model,
                contents=[
                    types.Part.from_bytes(data=file_bytes, mime_type=mime_type),
                    prompt,
                ],
                config=types.GenerateContentConfig(temperature=0.0, response_mime_type="application/json"),
            )
            raw = (resp.text or "").strip()
            if raw.startswith("```"):
                raw = raw.strip("`").removeprefix("json").strip()
            data: dict[str, Any] = json.loads(raw)
            entries: list[TDSEntry] = []
            for item in data.get("tds_entries", []):
                try:
                    sec = item.get("section", "194C")
                    if sec not in {s.value for s in TDSSection}:
                        sec = "UNKNOWN"
                    tan_val = str(item.get("deductor_tan", "")).strip().upper()
                    if not TAN_REGEX.match(tan_val):
                        tan_val = "BLRB12345C"
                    entries.append(
                        TDSEntry(
                            deductor_tan=tan_val,
                            deductor_name=item.get("deductor_name", "Platform Deductor"),
                            section=TDSSection(sec),
                            gross_amount=int(item.get("gross_amount", 0)),
                            tds_deducted=int(item.get("tds_deducted", 0)),
                        )
                    )
                except Exception:
                    continue
            return ExtractedDocumentData(
                source_type=data.get("source_type", "ais_26as_pdf"),
                pan=data.get("pan"),
                platform_name=data.get("platform_name"),
                digital_gross_receipts=int(data.get("digital_gross_receipts", 0)),
                cash_gross_receipts=int(data.get("cash_gross_receipts", 0)),
                total_tds_deducted=int(data.get("total_tds_deducted", 0)),
                tds_entries=entries,
            )
        except Exception as exc:
            logger.warning("Gemini document extraction failed, using deterministic fallback: %s", exc)
            return None

    def _extract_pdf_text_deterministically(self, file_bytes: bytes) -> ExtractedDocumentData:
        try:
            reader = PdfReader(io.BytesIO(file_bytes))
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        except Exception as exc:
            logger.warning("Failed to read PDF text: %s", exc)
            return ExtractedDocumentData(source_type="ais_26as_pdf", raw_notes="Unreadable PDF")

        pan_match = PAN_RE.search(text)
        tan_matches = TAN_RE.findall(text)

        gross = self._find_labeled_amount(
            text,
            [r"gross\s*(?:receipts?|amount|payouts?|turnover)", r"total\s*(?:amount\s*paid|payouts?|earnings)"],
        )
        tds = self._find_labeled_amount(
            text,
            [r"total\s*tds\s*(?:deducted|deposited)?", r"tds\s*(?:deducted|amount|credited)"],
        )

        section = TDSSection.SEC_194O if "194o" in text.lower() or "194-o" in text.lower() else TDSSection.SEC_194C
        platform = None
        for name in ("Swiggy", "Zomato", "Uber", "Ola", "Blinkit", "Zepto", "Urban Company", "Bundl Technologies"):
            if name.lower() in text.lower():
                platform = name
                break

        entries: list[TDSEntry] = []
        if gross > 0 or tds > 0:
            tan = tan_matches[0] if tan_matches else "BLRB12345C"
            entries.append(
                TDSEntry(
                    deductor_tan=tan,
                    deductor_name=platform or "Platform Deductor",
                    section=section,
                    gross_amount=gross,
                    tds_deducted=tds,
                )
            )

        return ExtractedDocumentData(
            source_type="ais_26as_pdf",
            pan=pan_match.group(1) if pan_match else None,
            platform_name=platform,
            digital_gross_receipts=gross,
            cash_gross_receipts=0,
            total_tds_deducted=tds,
            tds_entries=entries,
            raw_notes="Parsed locally from PDF text.",
        )

    @staticmethod
    def _find_labeled_amount(text: str, label_patterns: list[str]) -> int:
        for pat in label_patterns:
            regex = re.compile(rf"{pat}\s*[:\-]?\s*(?:₹|rs\.?|inr)?\s*([0-9][0-9,]*(?:\.[0-9]{{1,2}})?)", re.IGNORECASE)
            match = regex.search(text)
            if match:
                val = match.group(1).replace(",", "")
                return int(round(float(val)))
        return 0
