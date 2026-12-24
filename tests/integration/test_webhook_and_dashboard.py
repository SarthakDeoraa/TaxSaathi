"""End-to-end HTTP integration tests for WhatsApp Webhook, Simulator, Signed Exports, Dashboard, and Mock ERI."""

import hashlib
import hmac
import json
from pathlib import Path

from fastapi.testclient import TestClient

from taxsaathi.config import Settings
from taxsaathi.main import create_app


def _make_client(tmp_path: Path, eri_mode: str = "json_export") -> TestClient:
    kb_dir = Path(__file__).resolve().parents[2] / "knowledge_base" / "ay_2026_27"
    schema_path = Path(__file__).resolve().parents[2] / "schemas" / "ITR-4_2026_Main_V1.1.json"
    settings = Settings(
        eri_mode=eri_mode,
        database_url=f"sqlite:///{tmp_path / 'http_test.db'}",
        checkpoint_db_path=str(tmp_path / "checkpoints_http.db"),
        vector_db_path=str(tmp_path / "rag_http.db"),
        exports_dir=str(tmp_path / "exports"),
        knowledge_base_dir=str(kb_dir),
        schema_path=str(schema_path),
        gemini_api_key="",
        whatsapp_verify_token="secret-verify-token",
        whatsapp_app_secret="secret-app-key",
        public_base_url="http://testserver",
    )
    app = create_app(settings=settings)
    return TestClient(app)


def test_webhook_handshake_hmac_and_idempotency(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # 1. GET handshake
    ok = client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "secret-verify-token", "hub.challenge": "12345"})
    assert ok.status_code == 200
    assert ok.text == "12345"

    bad = client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "12345"})
    assert bad.status_code == 403

    # 2. POST webhook with invalid signature -> 403
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {"id": "wamid.test1", "from": "919876543210", "type": "text", "text": {"body": "Hi"}}
                            ]
                        }
                    }
                ]
            }
        ],
    }
    raw = json.dumps(payload).encode("utf-8")
    r_bad = client.post("/webhook", content=raw, headers={"X-Hub-Signature-256": "sha256=invalid"})
    assert r_bad.status_code == 403

    # 3. POST webhook with valid HMAC -> processed=1; duplicate wamid -> processed=0
    valid_sig = "sha256=" + hmac.new(b"secret-app-key", raw, hashlib.sha256).hexdigest()
    r1 = client.post("/webhook", content=raw, headers={"X-Hub-Signature-256": valid_sig})
    assert r1.status_code == 200
    assert r1.json()["processed"] == 1

    r2 = client.post("/webhook", content=raw, headers={"X-Hub-Signature-256": valid_sig})
    assert r2.status_code == 200
    assert r2.json()["processed"] == 0


def test_simulator_end_to_end_signed_json_download_and_dashboard(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    phone = "919111222333"

    # Simulator page renders
    assert client.get("/simulator").status_code == 200

    # Walk through full zero-OTP flow via /simulator/send
    client.post("/simulator/send", data={"phone_number": phone, "text": "Hi"})
    client.post("/simulator/send", data={"phone_number": phone, "button_id": "lang_en"})
    client.post("/simulator/send", data={"phone_number": phone, "button_id": "aadhaar_yes"})
    client.post("/simulator/send", data={"phone_number": phone, "button_id": "bank_yes"})
    client.post("/simulator/send", data={"phone_number": phone, "button_id": "consent_yes"})

    # Trigger an out-of-corpus TAX_DOUBT to verify dashboard escalation queue
    r_doubt = client.post(
        "/simulator/send",
        data={"phone_number": phone, "text": "What is the inheritance gift rule for ancestral farmland in France?"},
    )
    assert r_doubt.json()["intent"] == "TAX_DOUBT"

    client.post("/simulator/send", data={"phone_number": phone, "button_id": "intake_demo_b"})
    client.post("/simulator/send", data={"phone_number": phone, "button_id": "exp_itr4"})
    client.post("/simulator/send", data={"phone_number": phone, "text": "Ravi Kumar, Suresh Kumar"})
    client.post("/simulator/send", data={"phone_number": phone, "text": "ABCDE1234F, 1996-05-14"})
    client.post("/simulator/send", data={"phone_number": phone, "text": "SBI, SBIN0001234, 123456789012"})
    client.post("/simulator/send", data={"phone_number": phone, "text": "14B, Indiranagar, Bengaluru, 560038"})

    r_gen = client.post("/simulator/send", data={"phone_number": phone, "button_id": "confirm_generate"}).json()
    json_url = r_gen["json_download_url"]
    pdf_url = r_gen["pdf_download_url"]
    assert json_url and pdf_url

    # Download genuine application/json via signed HTTPS link
    json_path_part = json_url.replace("http://testserver", "")
    dl_json = client.get(json_path_part)
    assert dl_json.status_code == 200
    assert "application/json" in dl_json.headers["content-type"]
    assert dl_json.json()["ITR"]["ITR4"]["Refund"]["RefundDue"] == 4_000

    # Download Handoff PDF
    pdf_path_part = pdf_url.replace("http://testserver", "")
    dl_pdf = client.get(pdf_path_part)
    assert dl_pdf.status_code == 200
    assert "application/pdf" in dl_pdf.headers["content-type"]

    # Dashboard renders active session, escalation case, and export record
    dash = client.get("/dashboard")
    assert dash.status_code == 200
    assert "TAX_DOUBT" in dash.text
    assert "4,000" in dash.text

    # Resolve escalation #1
    res = client.post("/dashboard/escalations/1/resolve", data={"resolution_note": "Answered by CA"}, follow_redirects=False)
    assert res.status_code == 303


def test_auto_detect_public_base_url_from_cloudflare_proxy_headers(tmp_path: Path) -> None:
    """When PUBLIC_BASE_URL is blank, download links auto-use X-Forwarded-Proto + Host."""
    kb_dir = Path(__file__).resolve().parents[2] / "knowledge_base" / "ay_2026_27"
    schema_path = Path(__file__).resolve().parents[2] / "schemas" / "ITR-4_2026_Main_V1.1.json"
    settings = Settings(
        eri_mode="json_export",
        database_url=f"sqlite:///{tmp_path / 'auto_url.db'}",
        checkpoint_db_path=str(tmp_path / "checkpoints_auto.db"),
        vector_db_path=str(tmp_path / "rag_auto.db"),
        exports_dir=str(tmp_path / "exports_auto"),
        knowledge_base_dir=str(kb_dir),
        schema_path=str(schema_path),
        gemini_api_key="",
        public_base_url="",
    )
    client = TestClient(create_app(settings=settings))
    phone = "919222333444"
    proxy_headers = {
        "X-Forwarded-Proto": "https",
        "Host": "demo-tunnel.trycloudflare.com",
    }

    client.post("/simulator/send", data={"phone_number": phone, "text": "Hi"}, headers=proxy_headers)
    client.post("/simulator/send", data={"phone_number": phone, "button_id": "lang_en"}, headers=proxy_headers)
    client.post("/simulator/send", data={"phone_number": phone, "button_id": "aadhaar_yes"}, headers=proxy_headers)
    client.post("/simulator/send", data={"phone_number": phone, "button_id": "bank_yes"}, headers=proxy_headers)
    client.post("/simulator/send", data={"phone_number": phone, "button_id": "consent_yes"}, headers=proxy_headers)
    client.post("/simulator/send", data={"phone_number": phone, "button_id": "intake_demo_a"}, headers=proxy_headers)
    client.post("/simulator/send", data={"phone_number": phone, "button_id": "exp_itr4"}, headers=proxy_headers)
    client.post("/simulator/send", data={"phone_number": phone, "text": "Ravi Kumar, Suresh Kumar"}, headers=proxy_headers)
    client.post("/simulator/send", data={"phone_number": phone, "text": "ABCDE1234F, 1996-05-14"}, headers=proxy_headers)
    client.post("/simulator/send", data={"phone_number": phone, "text": "SBI, SBIN0001234, 123456789012"}, headers=proxy_headers)
    client.post("/simulator/send", data={"phone_number": phone, "text": "14B, Indiranagar, Bengaluru, 560038"}, headers=proxy_headers)

    r_gen = client.post("/simulator/send", data={"phone_number": phone, "button_id": "confirm_generate"}, headers=proxy_headers).json()
    assert r_gen["json_download_url"].startswith("https://demo-tunnel.trycloudflare.com/api/v1/exports/")
    assert r_gen["pdf_download_url"].startswith("https://demo-tunnel.trycloudflare.com/api/v1/exports/")


def test_mock_eri_rest_endpoints(tmp_path: Path) -> None:
    client = _make_client(tmp_path, eri_mode="mock")
    assert client.post("/mock-eri/v1.1/login", json={}).status_code == 200
    assert client.post("/mock-eri/v1.1/add-client", json={"pan": "ABCDE1234F", "dob": "1996-05-14"}).status_code == 200
    assert client.post("/mock-eri/v1.1/prefill", json={"pan": "ABCDE1234F"}).status_code == 200
    sub = client.post("/mock-eri/v1.1/submit", json={"pan": "ABCDE1234F", "itr_json": {"ITR": {}}}).json()
    ack = sub["acknowledgementNo"]
    assert client.post("/mock-eri/v1.1/everify", json={"acknowledgement_no": ack}).json()["eVerificationStatus"] == "VERIFIED"
    assert client.get(f"/mock-eri/v1.1/acknowledgement/{ack}").json()["everified"] is True
