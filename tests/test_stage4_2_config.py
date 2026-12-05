from datetime import date
from pathlib import Path

import pytest

from commodity_analytics.stage4_2_config import load_stage4_2_config


ROOT = Path(__file__).resolve().parents[1]
STAGE4_2_CONFIG = ROOT / "config" / "stage4_2.toml"
STAGE4_1_CONFIG = ROOT / "config" / "stage4.toml"
STAGE3_CONFIG = ROOT / "config" / "stage3.toml"
SEEDS_CONFIG = ROOT / "config" / "seeds.toml"


def load_config(path=STAGE4_2_CONFIG):
    return load_stage4_2_config(
        path,
        STAGE4_1_CONFIG,
        STAGE3_CONFIG,
        SEEDS_CONFIG,
    )


def replace_config_value(tmp_path, old, new):
    source = STAGE4_2_CONFIG.read_text(encoding="utf-8")
    assert old in source
    path = tmp_path / "stage4_2_invalid.toml"
    path.write_text(source.replace(old, new, 1), encoding="utf-8")
    return path


def test_load_stage4_2_config_validates_valuation_policy_and_upstream_conventions():
    config = load_config()

    assert config.stage == "4.2"
    assert config.configuration_version == "stage4-2.0"
    assert config.valuation_date == date(2025, 12, 31)
    assert config.portfolio_id == "PORT-SYN-CHF-001"
    assert config.reporting_currency == "CHF"
    assert config.energy_unit == "MWh"
    assert config.commodity_price_currency == "EUR"
    assert config.commodity_price_unit == "EUR/MWh"
    assert config.fx_quote_convention == "CHF_PER_EUR"
    assert config.valuation_method == "UNDISCOUNTED_FORWARD_MARK"
    assert config.discounting == "NONE"
    assert config.rounding == "PRESENTATION_ONLY"
    assert config.calculation_basis == "DELIVERY_MONTH"


def test_contract_support_and_outcome_statuses_are_explicit():
    config = load_config()

    assert dict(config.contract_support) == {
        "FIXED_PRICE_FORWARD": "SUPPORTED",
        "FLOATING_PRICE": "UNSUPPORTED",
        "COMMODITY_SWAP": "UNSUPPORTED",
        "EUROPEAN_CALL": "UNSUPPORTED",
        "EUROPEAN_PUT": "UNSUPPORTED",
        "SHAPED": "UNSUPPORTED",
        "VOLUME_FLEXIBLE": "UNSUPPORTED",
        "TAKE_OR_PAY": "UNSUPPORTED",
        "LOCATION_BASIS": "UNSUPPORTED",
    }
    assert dict(config.result_statuses) == {
        "valued": "VALUED",
        "excluded": "EXCLUDED",
        "unsupported": "UNSUPPORTED",
        "blocked": "BLOCKED",
    }
    assert config.required_contract_status == "OPEN"
    assert config.required_delivery_status == "PRE_DELIVERY"
    assert config.in_delivery_outcome == "UNSUPPORTED"
    assert config.non_open_outcome == "EXCLUDED"
    assert config.exception_excluded_outcome == "EXCLUDED"


def test_sign_convention_and_valuation_date_rules_are_defined():
    config = load_config()

    assert dict(config.sign_convention) == {"BUY": 1, "SELL": -1}
    assert config.valuation_date_source == "STAGE3_VALUATION_DATE"
    assert config.input_as_of_date_rule == "EXACT_VALUATION_DATE"
    assert config.first_forward_delivery_month == "NEXT_CALENDAR_MONTH"


def test_manifest_and_coverage_lifecycle_are_explicit():
    config = load_config()

    assert config.manifest_stage == "4.2"
    assert config.manifest_configuration_version == "stage4-2.0"
    assert config.foundation_stage == "4.1"
    assert config.foundation_configuration_version == "stage4-1.0"
    assert config.run_statuses == ("RUNNING", "SUCCESS", "FAILED")
    assert config.successful_manifest_means == "ENGINE_EXECUTION_COMPLETED"
    assert config.coverage_statuses == ("FULL", "PARTIAL", "FAILED")
    assert config.full_coverage_rule == "ALL_ELIGIBLE_CONTRACTS_VALUED"
    assert config.partial_coverage_rule == "UNSUPPORTED_OPEN_CONTRACT_EXISTS"
    assert config.failed_coverage_rule == "BLOCKING_CONTROL_FAILURE"
    assert config.non_open_exclusions_reduce_coverage is False
    assert config.partial_coverage_manifest_status == "SUCCESS"
    assert config.failed_coverage_manifest_status == "FAILED"


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('stage = "4.2"', 'stage = "4.3"', "stage must be 4.2"),
        (
            'configuration_version = "stage4-2.0"',
            'configuration_version = "stage4-3.0"',
            "Unsupported Stage 4.2 configuration version",
        ),
    ],
)
def test_loader_rejects_unsupported_stage_or_configuration_version(
    tmp_path, old, new, message
):
    path = replace_config_value(tmp_path, old, new)

    with pytest.raises(ValueError, match=message):
        load_config(path)


@pytest.mark.parametrize(
    ("old", "new", "field"),
    [
        ('valuation_date = "2025-12-31"', 'valuation_date = "2025-12-30"', "valuation_date"),
        ('portfolio_id = "PORT-SYN-CHF-001"', 'portfolio_id = "OTHER"', "portfolio_id"),
        ('reporting_currency = "CHF"', 'reporting_currency = "EUR"', "reporting_currency"),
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
def test_loader_rejects_conventions_that_differ_from_stage3_and_stage4_1(
    tmp_path, old, new, field
):
    path = replace_config_value(tmp_path, old, new)

    with pytest.raises(ValueError, match=f"{field} must match Stage"):
        load_config(path)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (
            'FIXED_PRICE_FORWARD = "SUPPORTED"',
            'FIXED_PRICE_FORWARD = "UNSUPPORTED"',
            "contract_support differs",
        ),
        (
            'EUROPEAN_CALL = "UNSUPPORTED"',
            'EUROPEAN_CALL = "SUPPORTED"',
            "contract_support differs",
        ),
        ('BUY = 1', 'BUY = -1', "sign_convention differs"),
        (
            'valued = "VALUED"',
            'valued = "SUPPORTED"',
            "result_statuses differs",
        ),
        (
            'method = "UNDISCOUNTED_FORWARD_MARK"',
            'method = "DISCOUNTED_FORWARD_MARK"',
            "Unsupported valuation method",
        ),
        ('discounting = "NONE"', 'discounting = "CURVE"', "does not support discounting"),
        (
            'rounding = "PRESENTATION_ONLY"',
            'rounding = "AGGREGATE_EACH_PERIOD"',
            "Rounding must be presentation-only",
        ),
    ],
)
def test_loader_rejects_unapproved_valuation_policy(
    tmp_path, old, new, message
):
    path = replace_config_value(tmp_path, old, new)

    with pytest.raises(ValueError, match=message):
        load_config(path)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (
            'required_delivery_status = "PRE_DELIVERY"',
            'required_delivery_status = "IN_DELIVERY"',
            "supports PRE_DELIVERY",
        ),
        (
            'non_open_outcome = "EXCLUDED"',
            'non_open_outcome = "BLOCKED"',
            "Non-open contracts must be marked EXCLUDED",
        ),
        (
            'input_as_of_date = "EXACT_VALUATION_DATE"',
            'input_as_of_date = "LATEST_AVAILABLE"',
            "Input as-of dates must equal",
        ),
        (
            'required_stage = "4.2"',
            'required_stage = "4.1"',
            "manifest stage must be 4.2",
        ),
        (
            'foundation_configuration_version = "stage4-1.0"',
            'foundation_configuration_version = "stage4-2.0"',
            "requires Stage 4.1 configuration",
        ),
        (
            'partial_when = "UNSUPPORTED_OPEN_CONTRACT_EXISTS"',
            'partial_when = "NEVER"',
            "Unsupported open contracts must result in PARTIAL",
        ),
        (
            'non_open_exclusions_reduce_coverage = false',
            'non_open_exclusions_reduce_coverage = true',
            "Non-open exclusions do not reduce coverage",
        ),
        (
            'partial_coverage_manifest_status = "SUCCESS"',
            'partial_coverage_manifest_status = "FAILED"',
            "Coverage and manifest lifecycle mapping is invalid",
        ),
    ],
)
def test_loader_rejects_unapproved_eligibility_date_and_lifecycle_rules(
    tmp_path, old, new, message
):
    path = replace_config_value(tmp_path, old, new)

    with pytest.raises(ValueError, match=message):
        load_config(path)


def test_stage4_2_config_does_not_add_random_seeds():
    data = STAGE4_2_CONFIG.read_text(encoding="utf-8")

    assert "seed" not in data.lower()
    assert "seeds" not in load_config().__dataclass_fields__
