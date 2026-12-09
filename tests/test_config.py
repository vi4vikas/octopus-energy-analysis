from pathlib import Path

from octopus_analysis.config import build_tariff_code, load_settings, parse_env_file


def test_parse_standard_env_ignores_informal_lines(tmp_path: Path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "# Comment line",
                "OCTOPUS_API_KEY=sk_live_demo_123",
                "OCTOPUS_MPAN=1200042498961",
                "OCTOPUS_SERIAL_NUMBER=A13LB06764",
                "OCTOPUS_LOOKBACK_YEARS=2",
                "informal key: should_be_ignored",
            ]
        ),
        encoding="utf-8",
    )

    parsed = parse_env_file(env_file)
    assert parsed["OCTOPUS_API_KEY"] == "sk_live_demo_123"
    assert parsed["OCTOPUS_MPAN"] == "1200042498961"
    assert parsed["OCTOPUS_SERIAL_NUMBER"] == "A13LB06764"
    assert parsed["OCTOPUS_LOOKBACK_YEARS"] == "2"
    assert "informal key" not in parsed

    cfg = load_settings(tmp_path)
    assert cfg.api_key == "sk_live_demo_123"
    assert cfg.mpan == "1200042498961"
    assert cfg.serial_number == "A13LB06764"
    assert cfg.lookback_years == 2
    assert cfg.tariff_code == "E-1R-AGILE-24-10-01-C"


def test_build_tariff_code():
    assert build_tariff_code("AGILE-24-10-01", "_c") == "E-1R-AGILE-24-10-01-C"
    assert build_tariff_code("AGILE-23-12-06", "H") == "E-1R-AGILE-23-12-06-H"
