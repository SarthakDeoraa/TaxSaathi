"""Unit tests for lock-screen privacy sanitizer, WhatsApp button/list limits, and HMAC verification."""

import hashlib
import hmac

import pytest

from taxsaathi.fsm.messages import QuickReplyButton
from taxsaathi.transport.privacy import mask_pan, mask_phone, sanitize_for_lockscreen
from taxsaathi.transport.webhook_router import verify_meta_signature
from taxsaathi.transport.whatsapp_client import WhatsAppCloudClient


def test_lockscreen_sanitizer_protects_first_line_pii() -> None:
    leaked_pan = "PAN ABCDE1234F verified\nNext line"
    sanitized = sanitize_for_lockscreen(leaked_pan, language="en")
    assert sanitized.splitlines()[0] == "TaxSaathi Update"
    assert "ABCDE1234F" not in sanitized.splitlines()[0]

    leaked_rupees = "Your refund of ₹36,000 is ready!"
    sanitized_rs = sanitize_for_lockscreen(leaked_rupees, language="hinglish")
    assert sanitized_rs.splitlines()[0] == "TaxSaathi Update"

    safe_msg = "Namaste! Welcome to TaxSaathi.\nYour refund is **Rs. 4,000**."
    assert sanitize_for_lockscreen(safe_msg, language="en") == "Namaste! Welcome to TaxSaathi.\nYour refund is *Rs. 4,000*."

    assert mask_pan("ABCDE1234F") == "ABXXXXX34F"
    assert mask_phone("+919876543210") == "XXXXXX3210"


def test_whatsapp_button_title_limit_and_list_fallback() -> None:
    with pytest.raises(ValueError, match="exceeds 20 chars"):
        QuickReplyButton("b1", "This button title is way too long for Meta")

    # <= 3 buttons -> interactive button payload
    p_btn = WhatsAppCloudClient.build_message_payload(
        "919876543210",
        "Choose:",
        [QuickReplyButton("a", "Yes"), QuickReplyButton("b", "No")],
    )
    assert p_btn["interactive"]["type"] == "button"
    assert len(p_btn["interactive"]["action"]["buttons"]) == 2

    # > 3 buttons -> automatically switches to interactive list payload
    p_list = WhatsAppCloudClient.build_message_payload(
        "919876543210",
        "Choose language:",
        [
            QuickReplyButton("l1", "English"),
            QuickReplyButton("l2", "Hinglish"),
            QuickReplyButton("l3", "Hindi"),
            QuickReplyButton("l4", "Tamil"),
        ],
    )
    assert p_list["interactive"]["type"] == "list"
    assert len(p_list["interactive"]["action"]["sections"][0]["rows"]) == 4


def test_meta_hmac_signature_verification() -> None:
    body = b'{"object":"whatsapp_business_account","entry":[]}'
    secret = "my-secret"
    valid_sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    assert verify_meta_signature(body, valid_sig, secret) is True
    assert verify_meta_signature(body, "sha256=deadbeef", secret) is False
    assert verify_meta_signature(body, None, secret) is False
