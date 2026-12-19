"""Configuration loader for standard KEY=VALUE .env files and environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_BASE_URL = "https://api.oegb-kraken.energy/v1"
DEFAULT_PRODUCT_CODE = "AGILE-24-10-01"
DEFAULT_TARIFF_CODE = "E-1R-AGILE-24-10-01-C"
DEFAULT_DB_PATH = "data/octopus.db"
DEFAULT_LOOKBACK_YEARS = 3
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000

KNOWN_AGILE_PRODUCTS: list[dict[str, str]] = [
    {
        "product_code": "AGILE-24-10-01",
        "label": "Agile Octopus Oct 2024 v1 (max ~2.2 yrs)",
    },
    {
        "product_code": "AGILE-24-04-03",
        "label": "Agile Octopus Apr 2024 v1 (~2.7 yrs)",
    },
    {
        "product_code": "AGILE-23-12-06",
        "label": "Agile Octopus Dec 2023 v1 (full 3+ yrs)",
    },
    {
        "product_code": "AGILE-FLEX-22-11-25",
        "label": "Agile Octopus Nov 2022 Flex",
    },
]


def parse_env_file(env_path: Path) -> dict[str, str]:
    """Parse a standard KEY=VALUE .env file."""
    if not env_path.exists():
        return {}

    parsed: dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            parsed[key] = value

    return parsed


def build_tariff_code(product_code: str, region: str = "C") -> str:
    """Build standard single-register electricity tariff code for a product & GSP region."""
    clean_region = region.strip().lstrip("_").upper() or "C"
    return f"E-1R-{product_code}-{clean_region}"


@dataclass(frozen=True)
class Settings:
    """Application settings resolved from environment variables and .env."""

    api_key: str
    mpan: str
    serial_number: str
    base_url: str
    product_code: str
    tariff_code: str
    db_path: Path
    lookback_years: int
    host: str
    port: int
    project_root: Path
    auth_username: str = "octopus"
    auth_password: str = ""

    @property
    def region(self) -> str:
        """Extract single-letter GSP region suffix from tariff_code (default C)."""
        parts = self.tariff_code.split("-")
        if parts and len(parts[-1]) == 1 and parts[-1].isalpha():
            return parts[-1].upper()
        return "C"


def load_settings(project_root: Path | None = None) -> Settings:
    """Load settings from .env in project_root overridden by process environment."""
    root = (project_root or Path.cwd()).resolve()
    file_env = parse_env_file(root / ".env")

    def get_val(key: str, default: str = "") -> str:
        return os.environ.get(key) or file_env.get(key) or default

    product_code = get_val("OCTOPUS_PRODUCT_CODE", DEFAULT_PRODUCT_CODE)
    tariff_code = get_val("OCTOPUS_TARIFF_CODE", build_tariff_code(product_code, "C"))
    raw_db_path = Path(get_val("OCTOPUS_DB_PATH", DEFAULT_DB_PATH))
    db_path = raw_db_path if raw_db_path.is_absolute() else (root / raw_db_path)

    return Settings(
        api_key=get_val("OCTOPUS_API_KEY", ""),
        mpan=get_val("OCTOPUS_MPAN", ""),
        serial_number=get_val("OCTOPUS_SERIAL_NUMBER", ""),
        base_url=get_val("OCTOPUS_BASE_URL", DEFAULT_BASE_URL).rstrip("/"),
        product_code=product_code,
        tariff_code=tariff_code,
        db_path=db_path,
        lookback_years=int(get_val("OCTOPUS_LOOKBACK_YEARS", str(DEFAULT_LOOKBACK_YEARS))),
        host=get_val("OCTOPUS_HOST", DEFAULT_HOST),
        port=int(get_val("OCTOPUS_PORT", str(DEFAULT_PORT))),
        project_root=root,
        auth_username=get_val("OCTOPUS_AUTH_USER", "octopus"),
        auth_password=get_val("OCTOPUS_AUTH_PASS", ""),
    )
