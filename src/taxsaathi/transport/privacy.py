"""Lock-screen privacy guard and PII masking utilities."""

from __future__ import annotations

import hashlib
import re

PAN_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
RUPEE_RE = re.compile(r"(?:₹|rs\.?|inr)\s*[0-9][0-9,]*", re.IGNORECASE)
LONG_DIGITS_RE = re.compile(r"\b\d{9,18}\b")

SAFE_LOCKSCREEN_HEADERS = {
    "en": "TaxSaathi Update",
    "hinglish": "TaxSaathi Update",
    "hi": "TaxSaathi अपडेट",
}


def mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)
    if len(digits) <= 4:
        return "XXXX"
    return f"XXXXXX{digits[-4:]}"


def hash_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)
    return hashlib.sha256(digits.encode("utf-8")).hexdigest()[:16]


def mask_pan(pan: str) -> str:
    cleaned = pan.strip().upper()
    if len(cleaned) != 10:
        return "XXXXXXXXXX"
    return f"{cleaned[:2]}XXXXX{cleaned[-3:]}"


def format_for_whatsapp(text: str) -> str:
    """Normalize Markdown **bold** -> WhatsApp *bold* and collapse excess blank lines."""
    if not text:
        return text
    cleaned = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def sanitize_for_lockscreen(text: str, language: str = "en") -> str:
    """Guarantee line 1 of every WhatsApp push message never exposes PAN, bank digits, or exact rupee figures."""
    if not text:
        return text
    text = format_for_whatsapp(text)
    lines = text.splitlines()
    first_line = lines[0]
    has_sensitive = bool(
        PAN_RE.search(first_line) or RUPEE_RE.search(first_line) or LONG_DIGITS_RE.search(first_line)
    )
    if has_sensitive:
        header = SAFE_LOCKSCREEN_HEADERS.get(language, "TaxSaathi Update")
        return f"{header}\n{text}"
    return text
