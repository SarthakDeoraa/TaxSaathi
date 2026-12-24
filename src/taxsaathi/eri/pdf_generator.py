"""ReportLab PDF generators for Rider 5-Step Portal Handoff and Mock ITR-V Acknowledgement."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from taxsaathi.core.models import ITR4FilingInput, TaxComputationResult


def generate_handoff_pdf(
    output_path: Path,
    filing: ITR4FilingInput,
    calc: TaxComputationResult,
    json_filename: str,
) -> Path:
    """Create a clean mobile-readable Tax Summary + 5-Step Assisted Portal Handoff PDF."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(output_path), pagesize=A4)
    width, height = A4

    # Header bar
    c.setFillColor(colors.HexColor("#0F766E"))
    c.rect(0, height - 32 * mm, width, 32 * mm, fill=True, stroke=False)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(20 * mm, height - 16 * mm, "TaxSaathi — ITR-4 (Sugam) Filing Handoff")
    c.setFont("Helvetica", 10)
    c.drawString(
        20 * mm,
        height - 24 * mm,
        f"Assessment Year {filing.assessment_year.value} | Zero-OTP Portal Upload Guide | Generated {date.today().isoformat()}",
    )

    y = height - 45 * mm
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 12)
    c.drawString(20 * mm, y, "1. Taxpayer & Computation Summary (Section 44AD)")
    y -= 8 * mm

    c.setFont("Helvetica", 10)
    rows = [
        ("Taxpayer Name", filing.personal.full_name),
        ("PAN (Masked)", filing.personal.masked_pan),
        ("Business Nature", f"{filing.business_code.value} — {filing.business_code.label}"),
        ("Digital Gross Receipts", f"Rs. {calc.digital_gross_receipts:,}"),
        ("Cash Gross Receipts", f"Rs. {calc.cash_gross_receipts:,}"),
        ("Declared Profit (Sec 44AD)", f"Rs. {calc.declared_business_profit:,}"),
        ("Income Tax Liability (New Regime)", f"Rs. {calc.total_tax_liability:,}"),
        ("Total TDS Credit (Form 26AS / AIS)", f"Rs. {calc.total_tds_deducted:,}"),
        ("Estimated Tax Refund Due", f"Rs. {calc.refund_due:,}"),
        ("Refund Bank Account", f"{filing.personal.bank_account.bank_name} ({filing.personal.bank_account.ifsc_code})"),
        ("ITR-4 JSON Filename", json_filename),
    ]
    for label, value in rows:
        c.setFont("Helvetica-Bold", 10)
        c.drawString(22 * mm, y, f"{label}:")
        c.setFont("Helvetica", 10)
        c.drawString(88 * mm, y, str(value))
        y -= 6.5 * mm

    y -= 6 * mm
    c.setFont("Helvetica-Bold", 12)
    c.drawString(20 * mm, y, "2. 5-Step Assisted Mobile Portal Handoff (incometax.gov.in)")
    y -= 8 * mm

    steps = [
        "Step 1: Open https://www.incometax.gov.in on your phone browser and log in with your PAN & password.",
        f"Step 2: Tap e-File -> Income Tax Returns -> File Income Tax Return -> Select AY {filing.assessment_year.value}.",
        "Step 3: Choose Mode of Filing = 'Offline', Filing Type = '139(1) Original', and ITR Type = 'ITR-4'.",
        f"Step 4: Tap 'Attach File' and upload your downloaded JSON file ({json_filename}).",
        "Step 5: Review the summary and complete Aadhaar OTP e-Verification directly on the government portal.",
    ]
    c.setFont("Helvetica", 10)
    for step in steps:
        c.drawString(22 * mm, y, step)
        y -= 7 * mm

    y -= 6 * mm
    c.setFillColor(colors.HexColor("#FEF3C7"))
    c.rect(20 * mm, y - 24 * mm, width - 40 * mm, 28 * mm, fill=True, stroke=False)
    c.setFillColor(colors.HexColor("#92400E"))
    c.setFont("Helvetica-Bold", 10)
    c.drawString(24 * mm, y - 3 * mm, "IMPORTANT DEADLINES & REFUND TIPS:")
    c.setFont("Helvetica", 9.5)
    c.drawString(24 * mm, y - 10 * mm, "- Complete e-Verification within 30 days of upload (otherwise Condonation of Delay is needed).")
    c.drawString(24 * mm, y - 16 * mm, "- Refunds are credited in 15-45 days to your pre-validated PAN-matched bank account.")
    c.drawString(24 * mm, y - 22 * mm, "- Delayed >60 days? Use Services -> Refund Reissue or call CPC Helpline 1800-103-0025.")

    c.showPage()
    c.save()
    return output_path


def generate_mock_itrv_pdf(
    output_path: Path,
    filing: ITR4FilingInput,
    calc: TaxComputationResult,
    acknowledgement_no: str,
) -> Path:
    """Generate a clearly watermarked simulated ITR-V Acknowledgement PDF for ERI_MODE=mock demos."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(output_path), pagesize=A4)
    width, height = A4

    # Diagonal DEMO watermark
    c.saveState()
    c.setFillColor(colors.HexColor("#E5E7EB"))
    c.setFont("Helvetica-Bold", 48)
    c.translate(width / 2, height / 2)
    c.rotate(35)
    c.drawCentredString(0, 0, "SIMULATED DEMO ITR-V")
    c.restoreState()

    c.setFillColor(colors.HexColor("#1E3A8A"))
    c.rect(0, height - 30 * mm, width, 30 * mm, fill=True, stroke=False)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(20 * mm, height - 15 * mm, "INDIAN INCOME TAX RETURN ACKNOWLEDGEMENT (MOCK DEMO)")
    c.setFont("Helvetica", 10)
    c.drawString(20 * mm, height - 23 * mm, f"Form ITR-4 (Sugam) | AY {filing.assessment_year.value} | ERI_MODE=mock")

    y = height - 48 * mm
    c.setFillColor(colors.black)
    details = [
        ("Acknowledgement Number", acknowledgement_no),
        ("Date of Filing (Simulated)", date.today().isoformat()),
        ("Name of Assessee", filing.personal.full_name.upper()),
        ("PAN", filing.personal.masked_pan),
        ("Filing Section", "139(1) - Original Return"),
        ("Gross Total Income (Sec 44AD)", f"Rs. {calc.gross_total_income:,}"),
        ("Total Tax Liability", f"Rs. {calc.total_tax_liability:,}"),
        ("Total TDS Claimed", f"Rs. {calc.total_tds_deducted:,}"),
        ("Refund Due", f"Rs. {calc.refund_due:,}"),
        ("e-Verification Status", "SIMULATED_AADHAAR_OTP_VERIFIED"),
    ]
    for label, val in details:
        c.setFont("Helvetica-Bold", 10)
        c.drawString(22 * mm, y, f"{label}:")
        c.setFont("Helvetica", 10)
        c.drawString(85 * mm, y, str(val))
        y -= 8 * mm

    c.setFont("Helvetica-Oblique", 9)
    c.setFillColor(colors.HexColor("#6B7280"))
    c.drawString(
        20 * mm,
        25 * mm,
        "NOTE: Generated by TaxSaathi MockERIAdapter for portfolio/demo testing only. Not an official ITD filing.",
    )
    c.showPage()
    c.save()
    return output_path
