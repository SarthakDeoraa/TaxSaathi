"""Deterministic TDS section diagnostics (194C, 194-O, 206AA) and AIS reconciliation."""

from __future__ import annotations

from taxsaathi.core.models import (
    ReconciliationResult,
    TDSDiagnosticResult,
    TDSEntry,
    TDSSection,
)


class TDSClassifier:
    """Classifies TDS deductions, flags Section 206AA anomalies, and reconciles AIS vs app payouts."""

    @staticmethod
    def diagnose(entries: list[TDSEntry]) -> TDSDiagnosticResult:
        total_gross = sum(e.gross_amount for e in entries)
        total_tds = sum(e.tds_deducted for e in entries)
        affected_deductors: list[str] = []
        detected_sections: set[str] = set()
        alerts: list[str] = []

        for entry in entries:
            detected_sections.add(entry.section.value)
            rate = entry.effective_tds_rate

            # Section 194C normal rate = 1%, Section 206AA no-PAN rate = 20%
            if entry.section == TDSSection.SEC_194C and rate >= 15.0:
                affected_deductors.append(entry.deductor_name)
                alerts.append(
                    f"High TDS ({rate:.1f}%) detected from {entry.deductor_name} under Section 194C/206AA. "
                    "This usually happens when your PAN is missing or not Aadhaar-linked on the delivery app. "
                    "Update your PAN in the app to drop future deductions from 20% to 1%, and file ITR-4 to claim a full refund."
                )
            # Section 194-O normal rate = 0.1% (from Oct 2024), Section 206AA no-PAN rate = 5%
            elif entry.section == TDSSection.SEC_194O and rate >= 3.5:
                affected_deductors.append(entry.deductor_name)
                alerts.append(
                    f"Higher Section 194-O TDS ({rate:.1f}%) detected from {entry.deductor_name} "
                    "(normal rate is 0.1% with valid PAN, 5% without PAN u/s 206AA). "
                    "Link your PAN on the platform app and claim the excess TDS as a refund."
                )
            elif entry.section == TDSSection.UNKNOWN and rate >= 15.0:
                affected_deductors.append(entry.deductor_name)
                alerts.append(
                    f"Unusually high TDS ({rate:.1f}%) detected from {entry.deductor_name} — likely Section 206AA "
                    "(missing/unlinked PAN). Update PAN on the app and file ITR-4 for refund."
                )

        has_206aa = len(affected_deductors) > 0
        prior_year_note = None
        if has_206aa:
            prior_year_note = (
                "If 20% TDS was also deducted in earlier financial years, you can still apply for prior-year "
                "refund recovery via a Section 119(2)(b) condonation of delay application within 5 years from "
                "the end of the relevant Assessment Year (CBDT Circular 11/2024). Note: ITR-U cannot be used for refunds."
            )

        return TDSDiagnosticResult(
            total_gross_from_tds=total_gross,
            total_tds_deducted=total_tds,
            has_206aa_no_pan_deduction=has_206aa,
            affected_deductors=affected_deductors,
            detected_sections=sorted(detected_sections),
            alerts=alerts,
            prior_year_recovery_note=prior_year_note,
        )

    @staticmethod
    def reconcile_app_vs_ais(
        app_reported_total: int,
        ais_26as_total: int,
        tolerance_pct: float = 5.0,
    ) -> ReconciliationResult:
        """Cross-checks platform app payout summary against Form 26AS / AIS totals."""
        if app_reported_total == 0 and ais_26as_total == 0:
            return ReconciliationResult(
                app_reported_total=0,
                ais_26as_total=0,
                difference=0,
                difference_pct=0.0,
                is_reconciled=True,
                likely_reporting_lag=False,
                escalate_to_ca=False,
                notes=["No payout totals to reconcile."],
            )

        diff = app_reported_total - ais_26as_total
        base = max(app_reported_total, ais_26as_total, 1)
        diff_pct = round((abs(diff) / base) * 100.0, 2)
        notes: list[str] = []

        if diff_pct <= tolerance_pct:
            notes.append("App payout summary and AIS/Form 26AS totals match within acceptable tolerance.")
            return ReconciliationResult(
                app_reported_total=app_reported_total,
                ais_26as_total=ais_26as_total,
                difference=diff,
                difference_pct=diff_pct,
                is_reconciled=True,
                likely_reporting_lag=False,
                escalate_to_ca=False,
                notes=notes,
            )

        # App shows MORE than AIS -> common due to 30-day / quarterly TDS return filing lag
        if diff > 0 and diff_pct <= 25.0:
            notes.append(
                f"Your app payouts (₹{app_reported_total:,}) are ₹{diff:,} ({diff_pct:.1f}%) higher than AIS/26AS "
                f"(₹{ais_26as_total:,}). Platforms file TDS returns quarterly/monthly with a 30+ day reporting lag. "
                "We will declare the higher gross receipts (app total) to stay compliant while claiming TDS reflected in 26AS."
            )
            return ReconciliationResult(
                app_reported_total=app_reported_total,
                ais_26as_total=ais_26as_total,
                difference=diff,
                difference_pct=diff_pct,
                is_reconciled=False,
                likely_reporting_lag=True,
                escalate_to_ca=False,
                notes=notes,
            )

        # AIS shows significantly MORE than app (possible missing platform/unrecognized income) or huge >25% gap
        notes.append(
            f"Significant mismatch ({diff_pct:.1f}%): App total is ₹{app_reported_total:,} vs AIS/26AS total "
            f"₹{ais_26as_total:,}. This may indicate another platform/income source or an AIS reporting error. "
            "Flagging for CA review before generating ITR-4 JSON."
        )
        return ReconciliationResult(
            app_reported_total=app_reported_total,
            ais_26as_total=ais_26as_total,
            difference=diff,
            difference_pct=diff_pct,
            is_reconciled=False,
            likely_reporting_lag=False,
            escalate_to_ca=True,
            notes=notes,
        )
