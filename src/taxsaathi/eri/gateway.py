"""Abstract ERIGateway interface and mode-based factory."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from taxsaathi.config import Settings, get_settings
from taxsaathi.core.models import ITR4FilingInput, TaxComputationResult


@dataclass
class ERIResult:
    mode: str  # json_export | mock
    success: bool
    computation: TaxComputationResult
    json_payload: dict[str, Any]
    json_file_path: Path | None = None
    json_download_url: str | None = None
    export_token: str | None = None
    pdf_file_path: Path | None = None
    pdf_download_url: str | None = None
    acknowledgement_no: str | None = None
    handoff_steps: list[str] = field(default_factory=list)
    summary_message: str = ""


class ERIGateway(ABC):
    """Common interface for zero-OTP JSON export and simulated/partner ERI submission."""

    @abstractmethod
    def process_return(self, filing: ITR4FilingInput, base_url: str | None = None) -> ERIResult:
        """Build, validate, and export/submit an ITR-4 return."""


def get_eri_gateway(settings: Settings | None = None) -> ERIGateway:
    cfg = settings or get_settings()
    if cfg.eri_mode == "mock":
        from taxsaathi.eri.mock_eri_adapter import MockERIAdapter

        return MockERIAdapter(settings=cfg)
    from taxsaathi.eri.json_export_adapter import JSONExportAdapter

    return JSONExportAdapter(settings=cfg)
