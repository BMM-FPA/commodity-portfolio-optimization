from pathlib import Path

from commodity_analytics.config import load_stage2a_config


ROOT = Path(__file__).resolve().parents[1]


def test_load_stage2a_config():
    config = load_stage2a_config(
        ROOT / "config" / "stage2a.toml",
        ROOT / "config" / "seeds.toml",
    )

    assert config.stage == "2A.1"
    assert config.configuration_version == "stage2a-1.0"
    assert str(config.start_date) == "2023-01-01"
    assert str(config.end_date) == "2025-12-31"
    assert config.forward_maturity_count == 24
    assert config.reporting_currency == "CHF"
    assert config.energy_unit == "MWh"
    assert config.fx_quote_convention == "CHF_PER_EUR"
    assert config.fx_seed == 260401
    assert config.spot_seed == 260402
    assert config.forward_curve_seed == 260403


def test_expected_record_counts():
    config = load_stage2a_config(
        ROOT / "config" / "stage2a.toml",
        ROOT / "config" / "seeds.toml",
    )

    assert config.expected_markets == 4
    assert config.expected_calendar_dates == 1096
    assert config.expected_business_dates == 783
    assert config.expected_delivery_months == 59
    assert config.expected_fx_observations == 783
    assert config.expected_spot_settlement_records == 3132
    assert config.expected_forward_curve_records == 75168
