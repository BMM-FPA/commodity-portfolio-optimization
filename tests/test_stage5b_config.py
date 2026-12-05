from datetime import date
from pathlib import Path

import pytest

from commodity_analytics.stage5b_config import load_stage5b_config


ROOT = Path(__file__).resolve().parents[1]
STAGE5B_CONFIG = ROOT / "config" / "stage5b.toml"
STAGE5A_CONFIG = ROOT / "config" / "stage5.toml"
STAGE4_2_CONFIG = ROOT / "config" / "stage4_2.toml"
STAGE4_1_CONFIG = ROOT / "config" / "stage4.toml"
STAGE3_CONFIG = ROOT / "config" / "stage3.toml"
STAGE2A_CONFIG = ROOT / "config" / "stage2a.toml"
SEEDS_CONFIG = ROOT / "config" / "seeds.toml"


def load_config(path=STAGE5B_CONFIG):
    return load_stage5b_config(
        path,
        STAGE5A_CONFIG,
        STAGE4_2_CONFIG,
        STAGE4_1_CONFIG,
        STAGE3_CONFIG,
        STAGE2A_CONFIG,
        SEEDS_CONFIG,
    )


def test_stage5b_config_loads_approved_history_and_upstream_conventions():
    config = load_config()

    assert config.stage == "5B"
    assert config.configuration_version == "stage5b-1.0"
    assert config.valuation_date == date(2025, 12, 31)
    assert config.portfolio_id == "PORT-SYN-CHF-001"
    assert config.reporting_currency == "CHF"
    assert config.energy_unit == "MWh"
    assert config.commodity_price_currency == "EUR"
    assert config.commodity_price_unit == "EUR/MWh"
    assert config.fx_quote_convention == "CHF_PER_EUR"
    assert config.historical_start_date == date(2023, 1, 1)
    assert config.historical_end_date == date(2025, 12, 31)
    assert config.expected_business_dates == 783
    assert config.expected_scenarios == 782
    assert config.markets == ("APN", "APS", "HGG", "AGH")
    assert config.forward_ranks == 24
    assert config.expected_forward_curve_records == 75168
    assert config.expected_fx_records == 783
    assert config.expected_forward_curve_seed == 260403
    assert config.expected_fx_seed == 260401
    assert config.scenario_method == "HISTORICAL_TENOR_SIMPLE_RETURN"
    assert config.curve_mapping == "CURVE_RANK"
    assert config.fx_method == "PAIRED_SIMPLE_RETURN"
    assert config.valuation_method == "UNDISCOUNTED_FORWARD_MARK"
    assert config.discounting == "NONE"
    assert config.rounding == "PRESENTATION_ONLY"
    assert config.direction_sign == "BUY_POSITIVE_SELL_NEGATIVE"
    assert dict(config.coverage_statuses) == {
        "FULL": "FULL",
        "PARTIAL": "PARTIAL",
        "FAILED": "FAILED",
    }


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('stage = "5B"', 'stage = "5C"', "stage must be 5B"),
        (
            'configuration_version = "stage5b-1.0"',
            'configuration_version = "stage5b-2.0"',
            "Unsupported Stage 5B",
        ),
        (
            'valuation_date = "2025-12-31"',
            'valuation_date = "2025-12-30"',
            "valuation_date",
        ),
        (
            'expected_scenarios = 782',
            'expected_scenarios = 781',
            "expected_scenarios",
        ),
        (
            'method = "HISTORICAL_TENOR_SIMPLE_RETURN"',
            'method = "SPOT_PRICE_SHOCK"',
            "scenario method",
        ),
        (
            'curve_mapping = "CURVE_RANK"',
            'curve_mapping = "DELIVERY_MONTH"',
            "curve mapping",
        ),
        (
            'direction_sign = "BUY_POSITIVE_SELL_NEGATIVE"',
            'direction_sign = "SELL_POSITIVE_BUY_NEGATIVE"',
            "direction sign",
        ),
    ],
)
def test_stage5b_config_rejects_unapproved_values(tmp_path, old, new, message):
    source = STAGE5B_CONFIG.read_text(encoding="utf-8")
    assert old in source
    path = tmp_path / "stage5b-invalid.toml"
    path.write_text(source.replace(old, new, 1), encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        load_config(path)
