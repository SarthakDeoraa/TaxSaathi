"""Optional MockERIAdapter (ERI_MODE=mock) simulating all 6 official Type-2 ERI flows."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from itsdangerous import URLSafeTimedSerializer

from taxsaathi.config import Settings, get_settings
from taxsaathi.core.itr4_builder import ITR4SchemaBuilder
from taxsaathi.core.models import ITR4FilingInput
from taxsaathi.eri.gateway import ERIGateway, ERIResult
from taxsaathi.eri.json_export_adapter import purge_expired_exports
from taxsaathi.eri.mock_eri_router import (
    AddClientRequest,
    EVerifyRequest,
    LoginRequest,
    PrefillRequest,
    SubmitReturnRequest,
    api_acknowledgement_flow,
    api_add_client_v1_1,
    api_everify_v1_1,
    api_login_v1_1,
    api_prefill_v1_1,
    api_submit_v1_1,
)
from taxsaathi.eri.pdf_generator import generate_mock_itrv_pdf


class MockERIAdapter(ERIGateway):
    """Simulates all 6 ITD Type-2 ERI endpoints and generates a simulated ITR-V Acknowledgement PDF."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.settings.ensure_dirs()
        self.builder = ITR4SchemaBuilder(schema_path=self.settings.schema_path)
        self.serializer = URLSafeTimedSerializer(self.settings.export_signing_secret, salt="taxsaathi-export")

    def process_return(self, filing: ITR4FilingInput, base_url: str | None = None) -> ERIResult:
        purge_expired_exports(self.settings.exports_dir, self.settings.export_link_ttl_seconds)
        payload, calc = self.builder.build(filing)

        # Execute the 6 simulated official Type-2 ERI steps
        api_login_v1_1(LoginRequest())
        api_add_client_v1_1(AddClientRequest(pan=filing.personal.pan, dob=filing.personal.dob.isoformat()))
        api_prefill_v1_1(PrefillRequest(pan=filing.personal.pan, assessment_year=filing.assessment_year.value))
        submit_resp = api_submit_v1_1(
            SubmitReturnRequest(
                pan=filing.personal.pan,
                assessment_year=filing.assessment_year.value,
                itr_json=payload,
            )
        )
        ack_no = submit_resp["acknowledgementNo"]
        api_everify_v1_1(EVerifyRequest(acknowledgement_no=ack_no))
        api_acknowledgement_flow(ack_no)

        file_id = uuid.uuid4().hex[:10]
        exports_dir = Path(self.settings.exports_dir)
        exports_dir.mkdir(parents=True, exist_ok=True)
        json_filename = f"MOCK_ITR4_{ack_no}_{file_id}.json"
        pdf_filename = f"MOCK_ITRV_{ack_no}_{file_id}.pdf"
        json_path = exports_dir / json_filename
        pdf_path = exports_dir / pdf_filename

        json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        generate_mock_itrv_pdf(pdf_path, filing, calc, ack_no)

        json_token = self.serializer.dumps({"fid": json_filename, "kind": "json"})
        pdf_token = self.serializer.dumps({"fid": pdf_filename, "kind": "pdf"})
        base = (self.settings.public_base_url.strip() or base_url or "http://localhost:8000").rstrip("/")

        json_url = f"{base}/api/v1/exports/{json_token}/{json_filename}"
        pdf_url = f"{base}/api/v1/exports/{pdf_token}/{pdf_filename}"

        summary = (
            "Demo Mode (ERI_MODE=mock): Simulated ITR-4 submission & e-Verification complete!\n"
            f"Simulated Acknowledgement No: {ack_no}\n"
            f"Declared Profit: Rs. {calc.declared_business_profit:,} | Refund Due: Rs. {calc.refund_due:,}\n"
            f"Simulated ITR-V PDF: {pdf_url}\n"
            f"ITR-4 JSON: {json_url}"
        )

        return ERIResult(
            mode="mock",
            success=True,
            computation=calc,
            json_payload=payload,
            json_file_path=json_path,
            json_download_url=json_url,
            export_token=json_token,
            pdf_file_path=pdf_path,
            pdf_download_url=pdf_url,
            acknowledgement_no=ack_no,
            handoff_steps=[
                "Simulated API_Login_v1.1 -> OK",
                "Simulated API_AddClientFlow_v1.1 -> OK",
                "Simulated API_Prefill_v1.1 -> OK",
                f"Simulated API_SubmitFlow_v1.1 -> Ack {ack_no}",
                "Simulated API_Everify_Return_v1.1 -> VERIFIED",
                "Simulated API_AcknowledgementFlow -> ITR-V PDF generated",
            ],
            summary_message=summary,
        )
