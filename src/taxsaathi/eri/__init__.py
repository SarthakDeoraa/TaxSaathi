"""ERIGateway layer: primary zero-OTP JSONExportAdapter and optional MockERIAdapter."""

from taxsaathi.eri.gateway import ERIGateway, ERIResult, get_eri_gateway
from taxsaathi.eri.json_export_adapter import JSONExportAdapter
from taxsaathi.eri.mock_eri_adapter import MockERIAdapter

__all__ = ["ERIGateway", "ERIResult", "JSONExportAdapter", "MockERIAdapter", "get_eri_gateway"]
