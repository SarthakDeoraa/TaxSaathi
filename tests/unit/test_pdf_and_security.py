"""Tests for encrypted AIS/26AS PDF unlocking, AIS reconciliation tool, Dashboard Basic Auth, and export TTL cleanup."""

import base64
import io
import os
import time
from pathlib import Path

from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from taxsaathi.ai.document_extractor import DocumentExtractor
from taxsaathi.config import Settings
from taxsaathi.eri.json_export_adapter import purge_expired_exports
from taxsaathi.graph.tools import DeterministicToolExecutor
from taxsaathi.main import create_app


def _make_encrypted_26as_pdf(password: str) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.drawString(40, 760, "FORM 26AS Annual Tax Statement")
    c.drawString(40, 740, "PAN: ABCDE1234F | Swiggy | TAN: BLRB12345C | Section: 194C")
    c.drawString(40, 720, "Gross Receipts: Rs. 4,00,000")
    c.drawString(40, 700, "Total TDS Deducted: Rs. 4,000")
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


def test_encrypted_26as_pdf_detection_and_unlock() -> None:
    enc_pdf = _make_encrypted_26as_pdf("14051996")
    extractor = DocumentExtractor(settings=Settings(gemini_api_key=""))

    # Without password/DOB -> cleanly flags needs_password=True
    locked = extractor.extract(enc_pdf, "application/pdf", "form26as.pdf")
    assert locked.needs_password is True
    assert locked.digital_gross_receipts == 0

    # Auto-unlocks with known_dob (DDMMYYYY) and extracts exact PAN, TAN, gross, and TDS
    unlocked = extractor.extract(enc_pdf, "application/pdf", "form26as.pdf", known_dob="1996-05-14")
    assert unlocked.needs_password is False
    assert unlocked.pan == "ABCDE1234F"
    assert unlocked.digital_gross_receipts == 400000
    assert unlocked.total_tds_deducted == 4000
    assert unlocked.tds_entries[0].deductor_tan == "BLRB12345C"


def test_reconcile_payouts_vs_ais_tool_lag_and_ca_escalation(tmp_path: Path) -> None:
    from conftest import build_test_orchestrator

    orch, db, _ = build_test_orchestrator(tmp_path)
    executor = DeterministicToolExecutor(db=db, rag=orch.runner.rag, eri_gateway=orch.runner.eri_gateway)

    # 12.5% higher app payout -> 30-day reporting lag, updates digital_gross_receipts to higher amount
    data: dict = {}
    res_lag, effects_lag = executor.execute(
        "reconcile_payouts_vs_ais",
        {"app_reported_total": 400000, "ais_26as_total": 350000},
        phone="919876543210",
        data=data,
        language="hinglish",
        request_base_url=None,
    )
    assert res_lag["likely_reporting_lag"] is True
    assert res_lag["escalate_to_ca"] is False
    assert data["digital_gross_receipts"] == 400000
    assert "force_fsm_state" not in effects_lag

    # Large AIS > app mismatch -> escalates to CA Dashboard
    res_esc, effects_esc = executor.execute(
        "reconcile_payouts_vs_ais",
        {"app_reported_total": 200000, "ais_26as_total": 450000},
        phone="919876543210",
        data=data,
        language="hinglish",
        request_base_url=None,
    )
    assert res_esc["escalate_to_ca"] is True
    assert effects_esc["force_fsm_state"] == "STATE_ESCALATED_CA_REVIEW"
    orch.runner.close()


def test_dashboard_basic_auth_and_export_ttl_sweeper(tmp_path: Path) -> None:
    kb_dir = Path(__file__).resolve().parents[2] / "knowledge_base" / "ay_2026_27"
    schema_path = Path(__file__).resolve().parents[2] / "schemas" / "ITR-4_2026_Main_V1.1.json"
    exports_dir = tmp_path / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)

    # Create one expired file (2 hours old) and one fresh file
    old_file = exports_dir / "old_return.json"
    fresh_file = exports_dir / "fresh_return.json"
    old_file.write_text("{}", encoding="utf-8")
    fresh_file.write_text("{}", encoding="utf-8")
    old_ts = time.time() - 7200
    os.utime(old_file, (old_ts, old_ts))

    removed = purge_expired_exports(exports_dir, ttl_seconds=3600)
    assert removed == 1
    assert not old_file.exists()
    assert fresh_file.exists()

    # Dashboard HTTP Basic Auth protection when DASHBOARD_PASSWORD is set
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'auth.db'}",
        checkpoint_db_path=str(tmp_path / "ckpt_auth.db"),
        vector_db_path=str(tmp_path / "rag_auth.db"),
        exports_dir=str(exports_dir),
        knowledge_base_dir=str(kb_dir),
        schema_path=str(schema_path),
        gemini_api_key="",
        dashboard_username="ca_admin",
        dashboard_password="super-secret-password",
    )
    client = TestClient(create_app(settings=settings))

    assert client.get("/dashboard").status_code == 401
    bad_hdr = {"Authorization": "Basic " + base64.b64encode(b"ca_admin:wrong").decode()}
    assert client.get("/dashboard", headers=bad_hdr).status_code == 401

    good_hdr = {"Authorization": "Basic " + base64.b64encode(b"ca_admin:super-secret-password").decode()}
    resp = client.get("/dashboard", headers=good_hdr)
    assert resp.status_code == 200
    assert "View LangGraph Topology" in resp.text
