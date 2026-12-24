"""Generate realistic synthetic Form 26AS PDFs (1% 194C, 20% 206AA, and password-protected) for local testing."""

from __future__ import annotations

import io
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas


def _render_26as_pdf(
    pan: str,
    name: str,
    deductor_name: str,
    deductor_tan: str,
    section: str,
    gross: int,
    tds: int,
    password: str | None = None,
) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    _, height = A4

    c.setFont("Helvetica-Bold", 14)
    c.drawString(20 * mm, height - 22 * mm, "FORM 26AS — Annual Tax Statement (SYNTHETIC TEST DOCUMENT)")
    c.setFont("Helvetica", 10)
    c.drawString(20 * mm, height - 32 * mm, "Financial Year: 2025-26 | Assessment Year: 2026-27")
    c.drawString(20 * mm, height - 40 * mm, f"Permanent Account Number (PAN): {pan}")
    c.drawString(20 * mm, height - 48 * mm, f"Name of Assessee: {name}")

    c.setFont("Helvetica-Bold", 11)
    c.drawString(20 * mm, height - 64 * mm, "PART A — Details of Tax Deducted at Source (Non-Salary)")
    c.setFont("Helvetica", 10)
    c.drawString(20 * mm, height - 74 * mm, f"Name of Deductor: {deductor_name}")
    c.drawString(20 * mm, height - 82 * mm, f"TAN of Deductor: {deductor_tan}")
    c.drawString(20 * mm, height - 90 * mm, f"Section: {section}")
    c.drawString(20 * mm, height - 98 * mm, f"Total Amount Paid / Credited (Gross Receipts): Rs. {gross:,}")
    c.drawString(20 * mm, height - 106 * mm, f"Total TDS Deducted: Rs. {tds:,}")

    c.showPage()
    c.save()
    raw_pdf = buf.getvalue()

    if not password:
        return raw_pdf

    reader = PdfReader(io.BytesIO(raw_pdf))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt(password)
    enc_buf = io.BytesIO()
    writer.write(enc_buf)
    return enc_buf.getvalue()


def main() -> None:
    out_dir = Path("data/samples")
    out_dir.mkdir(parents=True, exist_ok=True)

    samples = [
        (
            "sample_26as_194c_4lakh.pdf",
            _render_26as_pdf("ABCDE1234F", "RAVI KUMAR", "Bundl Technologies Pvt Ltd (Swiggy)", "BLRB12345C", "194C", 400000, 4000),
        ),
        (
            "sample_26as_206aa_20pct.pdf",
            _render_26as_pdf("ABCDE1234F", "RAVI KUMAR", "Zomato Limited", "DELZ98765A", "194C", 180000, 36000),
        ),
        (
            "sample_26as_encrypted_pw_14051996.pdf",
            _render_26as_pdf("ABCDE1234F", "RAVI KUMAR", "Bundl Technologies Pvt Ltd (Swiggy)", "BLRB12345C", "194C", 400000, 4000, password="14051996"),
        ),
    ]
    for fname, content in samples:
        target = out_dir / fname
        target.write_bytes(content)
        print(f"Created {target} ({len(content):,} bytes)")


if __name__ == "__main__":
    main()
