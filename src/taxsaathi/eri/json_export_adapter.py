"""Primary zero-OTP ITR-4 JSON Export Adapter with signed HTTPS download links and Handoff PDF."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from itsdangerous import URLSafeTimedSerializer

from taxsaathi.config import Settings, get_settings
from taxsaathi.core.itr4_builder import ITR4SchemaBuilder
from taxsaathi.core.models import ITR4FilingInput
from taxsaathi.eri.gateway import ERIGateway, ERIResult
from taxsaathi.eri.pdf_generator import generate_handoff_pdf


def purge_expired_exports(exports_dir: str | Path, ttl_seconds: int) -> int:
    """Delete exported .json/.pdf files older than ttl_seconds (DPDP data minimization)."""
    root = Path(exports_dir)
    if not root.exists():
        return 0
    cutoff = time.time() - max(ttl_seconds, 60)
    removed = 0
    for fpath in root.iterdir():
        if fpath.is_file() and fpath.suffix in {".json", ".pdf"}:
            try:
                if fpath.stat().st_mtime < cutoff:
                    fpath.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                continue
    return removed


class JSONExportAdapter(ERIGateway):
    """Generates a schema-valid ITR-4 JSON file + 5-step mobile portal handoff guide (zero OTPs)."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.settings.ensure_dirs()
        self.builder = ITR4SchemaBuilder(schema_path=self.settings.schema_path)
        self.serializer = URLSafeTimedSerializer(self.settings.export_signing_secret, salt="taxsaathi-export")

    def sign_token(self, file_id: str, kind: str = "json") -> str:
        return self.serializer.dumps({"fid": file_id, "kind": kind})

    def verify_token(self, token: str) -> dict[str, str]:
        return self.serializer.loads(token, max_age=self.settings.export_link_ttl_seconds)

    def process_return(self, filing: ITR4FilingInput, base_url: str | None = None) -> ERIResult:
        purge_expired_exports(self.settings.exports_dir, self.settings.export_link_ttl_seconds)
        payload, calc = self.builder.build(filing)
        file_id = uuid.uuid4().hex[:12]
        safe_pan = filing.personal.masked_pan.replace("X", "x")
        exports_dir = Path(self.settings.exports_dir)
        exports_dir.mkdir(parents=True, exist_ok=True)

        json_filename = f"ITR4_AY{filing.assessment_year.value}_{safe_pan}_{file_id}.json"
        pdf_filename = f"TaxSaathi_Handoff_AY{filing.assessment_year.value}_{safe_pan}_{file_id}.pdf"
        json_path = exports_dir / json_filename
        pdf_path = exports_dir / pdf_filename

        json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        generate_handoff_pdf(pdf_path, filing, calc, json_filename)

        json_token = self.sign_token(json_filename, kind="json")
        pdf_token = self.sign_token(pdf_filename, kind="pdf")
        base = (self.settings.public_base_url.strip() or base_url or "http://localhost:8000").rstrip("/")

        json_url = f"{base}/api/v1/exports/{json_token}/{json_filename}"
        pdf_url = f"{base}/api/v1/exports/{pdf_token}/{pdf_filename}"

        handoff_steps = [
            "1. Open https://www.incometax.gov.in and log in with your PAN & password.",
            f"2. Go to e-File -> Income Tax Returns -> File Income Tax Return -> Select AY {filing.assessment_year.value}.",
            "3. Choose Mode = Offline, Section = 139(1) Original, and ITR Type = ITR-4.",
            f"4. Upload your downloaded JSON file ({json_filename}).",
            "5. Complete Aadhaar OTP e-Verification directly on the government portal within 30 days!",
        ]

        summary = (
            "Your validated ITR-4 JSON is ready!\n"
            f"Declared Profit (Sec 44AD): Rs. {calc.declared_business_profit:,}\n"
            f"Tax Payable: Rs. {calc.tax_payable:,} | Estimated Refund: Rs. {calc.refund_due:,}\n\n"
            f"Download ITR-4 JSON: {json_url}\n"
            f"5-Step Handoff PDF: {pdf_url}\n\n"
            "Next Steps on incometax.gov.in (Zero OTP collected by TaxSaathi):\n"
            + "\n".join(handoff_steps)
        )

        return ERIResult(
            mode="json_export",
            success=True,
            computation=calc,
            json_payload=payload,
            json_file_path=json_path,
            json_download_url=json_url,
            export_token=json_token,
            pdf_file_path=pdf_path,
            pdf_download_url=pdf_url,
            handoff_steps=handoff_steps,
            summary_message=summary,
        )
