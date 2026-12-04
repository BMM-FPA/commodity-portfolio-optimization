from pathlib import Path

import pytest

from commodity_analytics.stage3_config import load_stage3_config
from commodity_analytics.stage3_rules import (
    validate_contract_delivery_state,
    validate_inclusion_flags,
)


ROOT = Path(__file__).resolve().parents[1]
STAGE3_CONFIG = ROOT / "config" / "stage3.toml"
SEEDS_CONFIG = ROOT / "config" / "seeds.toml"


def test_load_stage3_config_has_approved_allocations_and_dimensions():
    config = load_stage3_config(STAGE3_CONFIG, SEEDS_CONFIG)

    assert config.expected_contract_count == 1000
    assert sum(config.contract_allocation.values()) == 1000
    assert config.contract_allocation == {
        "FIXED_PRICE_FORWARD": 250,
        "FLOATING_PRICE": 140,
        "COMMODITY_SWAP": 160,
        "EUROPEAN_CALL": 90,
        "EUROPEAN_PUT": 70,
        "SHAPED": 100,
        "VOLUME_FLEXIBLE": 70,
        "TAKE_OR_PAY": 70,
        "LOCATION_BASIS": 50,
    }
    assert config.contract_status_counts == {
        "OPEN": 800,
        "SETTLED": 120,
        "EXPIRED": 50,
        "TERMINATED": 30,
    }
    assert config.delivery_status_counts == {
        "PRE_DELIVERY": 500,
        "IN_DELIVERY": 300,
        "COMPLETED": 170,
        "NOT_APPLICABLE": 30,
    }
    assert config.open_maturity_bucket_counts == {
        "0-3_MONTHS": 280,
        "4-12_MONTHS": 320,
        "13-24_MONTHS": 200,
    }
    assert sum(config.book_counts.values()) == 1000
    assert config.market_counts == {"APN": 275, "APS": 275, "HGG": 225, "AGH": 225}
    assert sum(config.counterparty_category_counts.values()) == 25
    assert config.seeds == {
        "contract_seed": 260404,
        "schedule_seed": 260405,
        "counterparty_seed": 260406,
    }
    assert config.reporting_currency == "CHF"
    assert config.energy_unit == "MWh"
    assert config.commodity_price_currency == "EUR"
    assert config.commodity_price_unit == "EUR/MWh"


def test_loader_rejects_allocation_that_does_not_match_approval(tmp_path):
    invalid_config = tmp_path / "stage3-invalid.toml"
    invalid_config.write_text(
        STAGE3_CONFIG.read_text(encoding="utf-8").replace(
            "FIXED_PRICE_FORWARD = 250",
            "FIXED_PRICE_FORWARD = 249",
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Contract-type allocation"):
        load_stage3_config(invalid_config, SEEDS_CONFIG)


@pytest.mark.parametrize(
    ("contract_status", "delivery_status", "maturity_bucket"),
    [
        ("OPEN", "PRE_DELIVERY", "0-3_MONTHS"),
        ("OPEN", "IN_DELIVERY", "13-24_MONTHS"),
        ("SETTLED", "COMPLETED", "NOT_APPLICABLE"),
        ("EXPIRED", "COMPLETED", "NOT_APPLICABLE"),
        ("TERMINATED", "NOT_APPLICABLE", "NOT_APPLICABLE"),
    ],
)
def test_valid_contract_and_delivery_state_combinations(
    contract_status, delivery_status, maturity_bucket
):
    validate_contract_delivery_state(
        contract_status,
        delivery_status,
        maturity_bucket,
    )


def test_invalid_contract_and_delivery_state_combination_is_rejected():
    with pytest.raises(ValueError, match="Invalid contract_status"):
        validate_contract_delivery_state(
            "OPEN",
            "COMPLETED",
            "0-3_MONTHS",
        )


def test_open_contract_exclusion_requires_scope_specific_blocking_exception():
    with pytest.raises(ValueError, match="blocking RISK exception"):
        validate_inclusion_flags("OPEN", False, True)

    validate_inclusion_flags(
        "OPEN",
        False,
        True,
        blocking_exception_scopes=("RISK",),
    )


def test_non_open_contracts_are_excluded_from_current_exposure():
    validate_inclusion_flags("SETTLED", False, False)
    with pytest.raises(ValueError, match="Non-OPEN"):
        validate_inclusion_flags("SETTLED", True, False)
