from datetime import date, datetime
from pathlib import Path

import pytest

from commodity_analytics.stage4_config import load_stage4_config
from commodity_analytics.valuation_models import (
    CONTRACT_VALUATION_SUPPORT,
    ValuationControlRecord,
    ValuationInputProvenance,
    ValuationRunMetadata,
)


ROOT = Path(__file__).resolve().parents[1]
STAGE4_CONFIG = ROOT / "config" / "stage4.toml"
STAGE3_CONFIG = ROOT / "config" / "stage3.toml"
SEEDS_CONFIG = ROOT / "config" / "seeds.toml"


def test_load_stage4_config_matches_stage3_foundation_conventions():
    config = load_stage4_config(STAGE4_CONFIG, STAGE3_CONFIG, SEEDS_CONFIG)

    assert config.stage == "4.1"
    assert config.configuration_version == "stage4-1.0"
    assert config.valuation_date == date(2025, 12, 31)
    assert config.portfolio_id == "PORT-SYN-CHF-001"
    assert config.reporting_currency == "CHF"
    assert config.energy_unit == "MWh"
    assert config.commodity_price_currency == "EUR"
    assert config.commodity_price_unit == "EUR/MWh"
    assert config.fx_quote_convention == "CHF_PER_EUR"
    assert "seeds" not in config.__dataclass_fields__


@pytest.mark.parametrize(
    ("old", "new", "field"),
    [
        ("2025-12-31", "2025-12-30", "valuation_date"),
        ("PORT-SYN-CHF-001", "PORT-OTHER-001", "portfolio_id"),
        ('reporting_currency = "CHF"', 'reporting_currency = "EUR"', "reporting_currency"),
        ('energy = "MWh"', 'energy = "GWh"', "energy_unit"),
        (
            'commodity_price_currency = "EUR"',
            'commodity_price_currency = "CHF"',
            "commodity_price_currency",
        ),
        ('commodity_price = "EUR/MWh"', 'commodity_price = "CHF/MWh"', "commodity_price_unit"),
        (
            'fx_quote_convention = "CHF_PER_EUR"',
            'fx_quote_convention = "EUR_PER_CHF"',
            "fx_quote_convention",
        ),
    ],
)
def test_loader_rejects_stage4_values_that_differ_from_stage3(
    tmp_path, old, new, field
):
    source = STAGE4_CONFIG.read_text(encoding="utf-8")
    assert old in source
    invalid_config = tmp_path / "stage4-invalid.toml"
    invalid_config.write_text(source.replace(old, new, 1), encoding="utf-8")

    with pytest.raises(ValueError, match=f"{field} must match Stage 3"):
        load_stage4_config(invalid_config, STAGE3_CONFIG, SEEDS_CONFIG)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('stage = "4.1"', 'stage = "4.2"', "stage must be 4.1"),
        (
            'configuration_version = "stage4-1.0"',
            'configuration_version = "stage4-2.0"',
            "Unsupported Stage 4 configuration version",
        ),
    ],
)
def test_loader_rejects_unsupported_stage_or_configuration_version(
    tmp_path, old, new, message
):
    source = STAGE4_CONFIG.read_text(encoding="utf-8")
    invalid_config = tmp_path / "stage4-invalid.toml"
    invalid_config.write_text(source.replace(old, new, 1), encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        load_stage4_config(invalid_config, STAGE3_CONFIG, SEEDS_CONFIG)


def test_support_matrix_covers_all_approved_contract_types_without_calculations():
    assert set(CONTRACT_VALUATION_SUPPORT) == {
        "FIXED_PRICE_FORWARD",
        "FLOATING_PRICE",
        "COMMODITY_SWAP",
        "EUROPEAN_CALL",
        "EUROPEAN_PUT",
        "SHAPED",
        "VOLUME_FLEXIBLE",
        "TAKE_OR_PAY",
        "LOCATION_BASIS",
    }
    assert all(
        support.foundation_status == "FOUNDATION_ONLY"
        and support.calculation_supported is False
        and support.future_prerequisites
        for support in CONTRACT_VALUATION_SUPPORT.values()
    )


def test_typed_records_cover_run_input_provenance_and_control_metadata():
    run: ValuationRunMetadata = {
        "run_id": "TEST-RUN",
        "stage": "4.1",
        "configuration_version": "stage4-1.0",
        "valuation_date": date(2025, 12, 31),
        "portfolio_id": "PORT-SYN-CHF-001",
        "reporting_currency": "CHF",
        "run_status": "RUNNING",
    }
    provenance: ValuationInputProvenance = {
        "run_id": run["run_id"],
        "dataset_name": "FORWARD_CURVES",
        "as_of_date": date(2025, 12, 31),
        "source_version": "synthetic-1.0",
        "seed_id": 260403,
        "record_count": 96,
        "content_fingerprint": None,
    }
    control: ValuationControlRecord = {
        "run_id": run["run_id"],
        "check_name": "INPUT_COVERAGE",
        "dataset_name": provenance["dataset_name"],
        "severity": "BLOCKING",
        "expected_value": "complete",
        "observed_value": "not_checked",
        "status": "WARN",
        "exception_message": None,
        "checked_at": datetime(2025, 12, 31),
    }

    assert run["stage"] == "4.1"
    assert provenance["seed_id"] == 260403
    assert control["severity"] == "BLOCKING"
