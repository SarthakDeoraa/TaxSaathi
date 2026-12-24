"""End-to-end integration test for optional ERI_MODE=mock demo simulation."""

from pathlib import Path

from conftest import build_test_orchestrator

from taxsaathi.fsm.orchestrator import IncomingMessage


def test_mock_eri_mode_generates_simulated_itrv_pdf(tmp_path: Path) -> None:
    orch, _, _ = build_test_orchestrator(tmp_path, eri_mode="mock")
    phone = "919999888877"

    orch.handle_message(IncomingMessage(phone_number=phone, text="Hi"))
    orch.handle_message(IncomingMessage(phone_number=phone, button_id="lang_en"))
    orch.handle_message(IncomingMessage(phone_number=phone, button_id="aadhaar_yes"))
    orch.handle_message(IncomingMessage(phone_number=phone, button_id="bank_yes"))
    orch.handle_message(IncomingMessage(phone_number=phone, button_id="consent_yes"))
    orch.handle_message(IncomingMessage(phone_number=phone, button_id="intake_demo_a"))
    orch.handle_message(IncomingMessage(phone_number=phone, button_id="exp_itr4"))
    orch.handle_message(IncomingMessage(phone_number=phone, text="Amit Sharma, Rajesh Sharma"))
    orch.handle_message(IncomingMessage(phone_number=phone, text="PQRST5678K, 1995-08-20"))
    orch.handle_message(IncomingMessage(phone_number=phone, text="HDFC Bank, HDFC0001234, 987654321098"))
    orch.handle_message(IncomingMessage(phone_number=phone, text="22A, Andheri, Mumbai, 400053"))

    r_gen = orch.handle_message(IncomingMessage(phone_number=phone, button_id="confirm_generate"))
    assert r_gen.metadata["eri_mode"] == "mock"
    assert r_gen.metadata["acknowledgement_no"].startswith("MOCK")
    assert r_gen.metadata["refund_due"] == 1_800
    assert r_gen.pdf_download_url is not None
    assert "MOCK_ITRV_" in r_gen.pdf_download_url
