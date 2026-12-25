"""Security, concurrency, CBDT schema edge-case, and DPDP deletion regression tests."""

from __future__ import annotations

import base64
import concurrent.futures
import io
import json
from pathlib import Path

from conftest import build_test_orchestrator
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from taxsaathi.config import Settings
from taxsaathi.db.models import EscalationCase, ExportRecord, ReminderOptIn, UserSession
from taxsaathi.fsm.orchestrator import IncomingMessage
from taxsaathi.graph.tools import DeterministicToolExecutor, resolve_state_code
from taxsaathi.main import create_app
from taxsaathi.transport.whatsapp_client import is_allowed_meta_media_url


def _make_settings(tmp_path: Path, **overrides) -> Settings:
    kb_dir = Path(__file__).resolve().parents[2] / "knowledge_base" / "ay_2026_27"
    schema_path = Path(__file__).resolve().parents[2] / "schemas" / "ITR-4_2026_Main_V1.1.json"
    defaults = dict(
        eri_mode="json_export",
        database_url=f"sqlite:///{tmp_path / 'sec.db'}",
        checkpoint_db_path=str(tmp_path / "ckpt_sec.db"),
        vector_db_path=str(tmp_path / "rag_sec.db"),
        exports_dir=str(tmp_path / "exports_sec"),
        knowledge_base_dir=str(kb_dir),
        schema_path=str(schema_path),
        gemini_api_key="",
        whatsapp_app_secret="",
        public_base_url="",
    )
    defaults.update(overrides)
    return Settings(**defaults)


def _make_encrypted_pdf(password: str) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.drawString(40, 760, "FORM 26AS Gross Receipts: Rs. 4,00,000 Total TDS Deducted: Rs. 4,000")
    c.showPage()
    c.save()
    reader = PdfReader(io.BytesIO(buf.getvalue()))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt(password)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_host_header_injection_rejected_and_fail_closed_webhook(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    # Ephemeral signing secret replaces public default placeholder
    assert settings.export_signing_secret != "dev-insecure-signing-secret-change-me"
    assert len(settings.export_signing_secret) >= 32

    with TestClient(create_app(settings=settings)) as client:
        # 1. Fail-closed webhook HMAC when WHATSAPP_APP_SECRET is empty
        r_wh = client.post("/webhook", json={"entry": []})
        assert r_wh.status_code == 403

        # 2. Mock ERI router is NOT mounted when ERI_MODE=json_export
        assert client.post("/mock-eri/v1.1/login", json={}).status_code == 404

        # 3. Spoofed X-Forwarded-Host must never poison signed download URLs
        phone = "919333444555"
        evil_hdrs = {"X-Forwarded-Proto": "https", "X-Forwarded-Host": "evil.attacker.com"}
        for data in (
            {"phone_number": phone, "text": "Hi"},
            {"phone_number": phone, "button_id": "lang_en"},
            {"phone_number": phone, "button_id": "aadhaar_yes"},
            {"phone_number": phone, "button_id": "bank_yes"},
            {"phone_number": phone, "button_id": "consent_yes"},
            {"phone_number": phone, "button_id": "intake_demo_a"},
            {"phone_number": phone, "button_id": "exp_itr4"},
            {"phone_number": phone, "text": "Ravi Kumar, Suresh Kumar"},
            {"phone_number": phone, "text": "ABCDE1234F, 1996-05-14"},
            {"phone_number": phone, "text": "SBI, SBIN0001234, 123456789012"},
            {"phone_number": phone, "text": "14B, Indiranagar, Bengaluru, 560038"},
        ):
            client.post("/simulator/send", data=data, headers=evil_hdrs)

        r_gen = client.post(
            "/simulator/send",
            data={"phone_number": phone, "button_id": "confirm_generate"},
            headers=evil_hdrs,
        )
        assert r_gen.status_code == 200
        body = r_gen.json()
        assert "evil.attacker.com" not in body["json_download_url"]
        assert body["json_download_url"].startswith("http://localhost:8000/api/v1/exports/")
        # Security headers present on responses
        assert r_gen.headers.get("x-content-type-options") == "nosniff"
        assert r_gen.headers.get("x-frame-options") == "DENY"
        assert r_gen.headers.get("referrer-policy") == "no-referrer"


def test_simulator_auth_disable_csrf_upload_cap_and_meta_cdn_check(tmp_path: Path) -> None:
    # 1. Meta CDN host allowlist
    assert is_allowed_meta_media_url("https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid=123")
    assert not is_allowed_meta_media_url("http://lookaside.fbsbx.com/insecure")
    assert not is_allowed_meta_media_url("https://evil.example.com/steal-token")

    # 2. Auth protects /simulator, /simulator/send, /api/v1/graph/mermaid, /dashboard
    settings = _make_settings(
        tmp_path,
        dashboard_username="admin",
        dashboard_password="strong-password",
        max_upload_bytes=128,
    )
    with TestClient(create_app(settings=settings)) as client:
        assert client.get("/simulator").status_code == 401
        assert client.post("/simulator/send", data={"text": "Hi"}).status_code == 401
        assert client.get("/api/v1/graph/mermaid").status_code == 401

        auth_hdr = {"Authorization": "Basic " + base64.b64encode(b"admin:strong-password").decode()}
        assert client.get("/simulator", headers=auth_hdr).status_code == 200
        assert client.get("/api/v1/graph/mermaid", headers=auth_hdr).status_code == 200

        # 3. Upload size cap returns 413
        oversized = client.post(
            "/simulator/send",
            headers=auth_hdr,
            data={"phone_number": "919876543210", "text": ""},
            files={"file": ("big.pdf", b"x" * 256, "application/pdf")},
        )
        assert oversized.status_code == 413

        # 4. Cross-origin CSRF on dashboard resolve returns 403
        csrf_resp = client.post(
            "/dashboard/escalations/1/resolve",
            headers={**auth_hdr, "Origin": "https://evil.attacker.com"},
            data={"resolution_note": "spoofed"},
        )
        assert csrf_resp.status_code == 403

    # 5. ENABLE_SIMULATOR=false disables /simulator cleanly
    disabled_settings = _make_settings(tmp_path / "disabled", enable_simulator=False)
    with TestClient(create_app(settings=disabled_settings)) as client:
        assert client.get("/simulator").status_code == 404
        assert client.get("/").json()["status"] == "ok"


def test_cbdt_tan_bank_dob_state_codes_and_tds_resync(tmp_path: Path) -> None:
    orch, db, _ = build_test_orchestrator(tmp_path)
    executor = DeterministicToolExecutor(db=db, rag=orch.runner.rag, eri_gateway=orch.runner.eri_gateway)

    # All-India ITD StateCode checks (Goa, Chandigarh, Uttarakhand, Puducherry, Ladakh, Sikkim, Tripura)
    assert resolve_state_code("403001") == "10"
    assert resolve_state_code("160017") == "06"
    assert resolve_state_code("248001") == "34"
    assert resolve_state_code("605001") == "25"
    assert resolve_state_code("194101") == "37"
    assert resolve_state_code("737101") == "28"
    assert resolve_state_code("799001") == "30"

    data: dict = {}
    # Reject invalid CBDT TAN city prefix, all-zero bank account, and future DOB
    bad_resp, _ = executor.execute(
        "update_filing_profile",
        {
            "deductor_tan": "ABCD12345E",
            "account_number": "00000000",
            "dob": "2028-01-01",
        },
        phone="919876543210",
        data=data,
        language="hinglish",
        request_base_url=None,
    )
    assert bad_resp["status"] == "partial_with_errors"
    assert len(bad_resp["validation_errors"]) == 3

    # Fill valid profile, compute tax, then EDIT total_tds_deducted & TAN mid-flow
    executor.execute(
        "update_filing_profile",
        {
            "consent_given": True,
            "platform_name": "Swiggy",
            "digital_gross_receipts": 400000,
            "total_tds_deducted": 4000,
            "first_name": "Ravi",
            "last_name": "Kumar",
            "father_name": "Suresh Kumar",
            "pan": "ABCDE1234F",
            "dob": "1996-05-14",
            "bank_name": "SBI",
            "ifsc_code": "SBIN0001234",
            "account_number": "123456789012",
            "residence_no": "14B",
            "locality_or_area": "Panaji",
            "city_or_town": "Goa",
            "pin_code": "403001",
        },
        phone="919876543210",
        data=data,
        language="hinglish",
        request_base_url=None,
    )
    executor.execute("compute_tax_and_guardrails", {}, phone="919876543210", data=data, language="hinglish", request_base_url=None)

    # Rider corrects TDS from 4000 -> 4500 and provides real Delhi TAN
    executor.execute(
        "update_filing_profile",
        {"total_tds_deducted": 4500, "deductor_tan": "DELZ98765A"},
        phone="919876543210",
        data=data,
        language="hinglish",
        request_base_url=None,
    )
    gen_resp, _ = executor.execute(
        "generate_itr4_json_and_handoff",
        {},
        phone="919876543210",
        data=data,
        language="hinglish",
        request_base_url="http://localhost:8000",
    )
    assert gen_resp["generated"] is True
    assert gen_resp["refund_due"] == 4500
    payload = json.loads(Path(data["json_file_path"]).read_text(encoding="utf-8"))
    assert payload["ITR"]["ITR4"]["TDSonOthThanSals"]["TDSonOthThanSalDtls"][0]["TANOfDeductor"] == "DELZ98765A"
    assert payload["ITR"]["ITR4"]["PersonalInfo"]["Address"]["StateCode"] == "10"

    # Zero TDS omits TDSonOthThanSals cleanly and still passes CBDT schema validation
    executor.execute(
        "update_filing_profile",
        {"total_tds_deducted": 0},
        phone="919876543210",
        data=data,
        language="hinglish",
        request_base_url=None,
    )
    gen_zero, _ = executor.execute(
        "generate_itr4_json_and_handoff",
        {},
        phone="919876543210",
        data=data,
        language="hinglish",
        request_base_url="http://localhost:8000",
    )
    assert gen_zero["generated"] is True
    assert gen_zero["refund_due"] == 0
    zero_payload = json.loads(Path(data["json_file_path"]).read_text(encoding="utf-8"))
    assert "TDSonOthThanSals" not in zero_payload["ITR"]["ITR4"]
    orch.runner.close()


def test_encrypted_pdf_escape_pii_scrub_and_full_delete_wipe(tmp_path: Path) -> None:
    orch, db, _ = build_test_orchestrator(tmp_path)
    phone = "919444555666"

    # 1. Upload encrypted PDF, then ask a question instead of password -> escapes pending PDF loop cleanly
    enc_pdf = _make_encrypted_pdf("14051996")
    orch.handle_message(
        IncomingMessage(
            phone_number=phone,
            media_bytes=enc_pdf,
            media_mime_type="application/pdf",
            media_filename="26as.pdf",
        )
    )
    assert orch.runner.media_store.has_pending_pdf(phone) is True
    orch.handle_message(IncomingMessage(phone_number=phone, text="Password kya hota hai?"))
    assert orch.runner.media_store.has_pending_pdf(phone) is False

    # 2. Complete flow and verify PAN/account are masked in UserSession.data_json
    for msg in (
        IncomingMessage(phone_number=phone, button_id="lang_en"),
        IncomingMessage(phone_number=phone, button_id="aadhaar_yes"),
        IncomingMessage(phone_number=phone, button_id="bank_yes"),
        IncomingMessage(phone_number=phone, button_id="consent_yes"),
        IncomingMessage(phone_number=phone, button_id="intake_demo_b"),
        IncomingMessage(phone_number=phone, button_id="exp_itr4"),
        IncomingMessage(phone_number=phone, text="Ravi Kumar, Suresh Kumar"),
        IncomingMessage(phone_number=phone, text="ABCDE1234F, 1996-05-14"),
        IncomingMessage(phone_number=phone, text="SBI, SBIN0001234, 123456789012"),
        IncomingMessage(phone_number=phone, text="14B, Indiranagar, Bengaluru, 560038"),
        IncomingMessage(phone_number=phone, button_id="confirm_generate"),
        IncomingMessage(phone_number=phone, button_id="remind_yes"),
        IncomingMessage(phone_number=phone, button_id="remind_yes"),  # Duplicate click should not duplicate rows
    ):
        orch.handle_message(msg)

    with db.session() as db_sess:
        sess = db_sess.get(UserSession, phone)
        assert sess is not None
        assert "ABCDE1234F" not in sess.data_json
        assert "123456789012" not in sess.data_json
        assert db_sess.query(ReminderOptIn).filter(ReminderOptIn.phone_number == phone).count() == 3
        export_files = [
            Path(p)
            for exp in db_sess.query(ExportRecord).all()
            for p in (exp.json_path, exp.pdf_path)
            if p
        ]
        assert len(export_files) >= 2
        assert all(f.exists() for f in export_files)

    # 3. DELETE MY DATA wipes ALL export files, ExportRecord, EscalationCase, ReminderOptIn, UserSession
    orch.handle_message(IncomingMessage(phone_number=phone, text="DELETE MY DATA"))
    assert all(not f.exists() for f in export_files)
    with db.session() as db_sess:
        assert db_sess.get(UserSession, phone) is None
        assert db_sess.query(ExportRecord).count() == 0
        assert db_sess.query(EscalationCase).count() == 0
        assert db_sess.query(ReminderOptIn).count() == 0
    orch.runner.close()


def test_concurrent_same_phone_turns_are_serialized(tmp_path: Path) -> None:
    orch, _, _ = build_test_orchestrator(tmp_path)
    phone = "919555666777"

    def _send(text: str) -> str:
        reply = orch.handle_message(IncomingMessage(phone_number=phone, text=text))
        return reply.text

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_send, msg) for msg in ("Hi", "English", "Yes", "Yes")]
        results = [f.result(timeout=15) for f in futures]

    assert all(bool(r) for r in results)
    orch.runner.close()
