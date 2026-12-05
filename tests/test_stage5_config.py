from datetime import date
from pathlib import Path

import pytest

from commodity_analytics.stage5_config import load_stage5a_config


ROOT = Path(__file__).resolve().parents[1]
STAGE5_CONFIG = ROOT / "config" / "stage5.toml"
STAGE4_2_CONFIG = ROOT / "config" / "stage4_2.toml"
STAGE4_1_CONFIG = ROOT / "config" / "stage4.toml"
STAGE3_CONFIG = ROOT / "config" / "stage3.toml"
SEEDS_CONFIG = ROOT / "config" / "seeds.toml"


def load_config(path=STAGE5_CONFIG):
    return load_stage5a_config(
        path,
        STAGE4_2_CONFIG,
        STAGE4_1_CONFIG,
        STAGE3_CONFIG,
        SEEDS_CONFIG,
    )


def test_stage5a_config_loads_approved_conventions():
    config = load_config()

    assert config.stage == "5A"
    assert config.configuration_version == "stage5a-1.0"
    assert config.valuation_date == date(2025, 12, 31)
    assert config.portfolio_id == "PORT-SYN-CHF-001"
    assert config.reporting_currency == "CHF"
    assert config.energy_unit == "MWh"
    assert config.commodity_price_currency == "EUR"
    assert config.commodity_price_unit == "EUR/MWh"
    assert config.fx_quote_convention == "CHF_PER_EUR"
    assert config.net_quantity_sign == "BUY_POSITIVE_SELL_NEGATIVE"
    assert config.valuation_currency == "EUR"
    assert dict(config.aggregation_levels) == {
        "portfolio": "PORTFOLIO",
        "book": "BOOK",
        "commodity": "COMMODITY",
        "market": "MARKET",
        "direction": "DIRECTION",
        "contract_status": "CONTRACT_STATUS",
    }
    assert dict(config.coverage_statuses) == {
        "FULL": "FULL",
        "PARTIAL": "PARTIAL",
        "FAILED": "FAILED",
    }


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('stage = "5A"', 'stage = "5B"', "stage must be 5A"),
        (
            'configuration_version = "stage5a-1.0"',
            'configuration_version = "stage5b-1.0"',
            "Unsupported Stage 5A",
        ),
        (
            'valuation_date = "2025-12-31"',
            'valuation_date = "2025-12-30"',
            "valuation_date",
        ),
        (
            'portfolio_id = "PORT-SYN-CHF-001"',
            'portfolio_id = "OTHER-PORTFOLIO"',
            "portfolio_id",
        ),
        (
            'reporting_currency = "CHF"',
            'reporting_currency = "EUR"',
            "reporting_currency",
        ),
        ('energy = "MWh"', 'energy = "GWh"', "energy_unit"),
        (
            'commodity_price_currency = "EUR"',
            'commodity_price_currency = "CHF"',
            "commodity_price_currency",
        ),
        (
            'commodity_price = "EUR/MWh"',
            'commodity_price = "CHF/MWh"',
            "commodity_price_unit",
        ),
        (
            'fx_quote_convention = "CHF_PER_EUR"',
            'fx_quote_convention = "EUR_PER_CHF"',
            "fx_quote_convention",
        ),
    ],
)
def test_stage5a_config_rejects_mismatches(tmp_path, old, new, message):
    source = STAGE5_CONFIG.read_text(encoding="utf-8")
    assert old in source
    path = tmp_path / "stage5-invalid.toml"
    path.write_text(source.replace(old, new, 1), encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        load_config(path)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (
            'net_quantity_sign = "BUY_POSITIVE_SELL_NEGATIVE"',
            'net_quantity_sign = "GROSS_ONLY"',
            "net quantity sign",
        ),
        (
            'valuation_currency = "EUR"',
            'valuation_currency = "CHF"',
            "source valuation currency",
        ),
        (
            'portfolio = "PORTFOLIO"',
            'portfolio = "ALL"',
            "differs",
        ),
    ],
)
def test_stage5a_config_rejects_unapproved_exposure_policy(
    tmp_path, old, new, message
):
    source = STAGE5_CONFIG.read_text(encoding="utf-8")
    assert old in source
    path = tmp_path / "stage5-invalid-policy.toml"
    path.write_text(source.replace(old, new, 1), encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        load_config(path)
