from collections import Counter
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from commodity_analytics.generate_contracts import (
    GeneratedPortfolio,
    generate_contracts,
)
from commodity_analytics.stage3_config import Stage3Config, load_stage3_config
from commodity_analytics.stage3_rules import (
    EXPECTED_BOOK_COUNTS,
    EXPECTED_COMMODITY_COUNTS,
    EXPECTED_CONTRACT_ALLOCATION,
    EXPECTED_CONTRACT_STATUSES,
    EXPECTED_COUNTERPARTY_CATEGORIES,
    EXPECTED_DELIVERY_STATUSES,
    EXPECTED_DIRECTION_COUNTS,
    EXPECTED_MARKETS,
    EXPECTED_OPEN_DELIVERY_STATUSES,
    EXPECTED_OPEN_MATURITY_BUCKETS,
)


ROOT = Path(__file__).resolve().parents[1]
CONFIG = load_stage3_config(
    ROOT / "config" / "stage3.toml",
    ROOT / "config" / "seeds.toml",
)


def generate() -> GeneratedPortfolio:
    return generate_contracts(CONFIG)


def _counter(rows, key):
    return dict(Counter(row[key] for row in rows))


def _fifth_weekday_after(month_end: date) -> date:
    current = month_end
    weekdays = 0
    while weekdays < 5:
        current += timedelta(days=1)
        if current.weekday() < 5:
            weekdays += 1
    return current


def _month_offset(start_month: date, end_month: date) -> int:
    return (end_month.year - start_month.year) * 12 + (
        end_month.month - start_month.month
    )


def test_generates_exactly_1000_contracts_with_unique_ids():
    result = generate()

    contract_ids = [contract["contract_id"] for contract in result.contracts]
    assert len(result.contracts) == 1000
    assert len(set(contract_ids)) == 1000
    assert all(contract_id.startswith("ST3-") for contract_id in contract_ids)


def test_generation_accepts_approved_valuation_date():
    assert len(generate_contracts(replace(CONFIG, valuation_date=date(2025, 12, 31))).contracts) == 1000


@pytest.mark.parametrize("valuation_date", [date(2025, 12, 15), date(2025, 11, 30)])
@pytest.mark.parametrize("direct_construction", [False, True])
def test_generation_rejects_unsupported_valuation_dates(valuation_date, direct_construction):
    if direct_construction:
        config = Stage3Config(**{**vars(CONFIG), "valuation_date": valuation_date})
    else:
        config = replace(CONFIG, valuation_date=valuation_date)
    with pytest.raises(ValueError, match="^Stage 3 valuation date must be 2025-12-31$"):
        generate_contracts(config)


def test_open_in_delivery_periods_follow_month_end_boundary():
    result = generate()
    contracts = {contract["contract_id"]: contract for contract in result.contracts}
    periods = [
        period for period in result.delivery_periods
        if contracts[period["contract_id"]]["contract_status"] == "OPEN"
        and contracts[period["contract_id"]]["delivery_status"] == "IN_DELIVERY"
    ]
    boundary = [period for period in periods if period["delivery_end_date"] == "2025-12-31"]
    future = [period for period in periods if period["delivery_end_date"] > "2025-12-31"]
    assert len(boundary) == 300
    assert all(period["period_status"] == "DELIVERED" for period in boundary)
    assert future
    assert all(period["period_status"] == "PLANNED" for period in future)
    assert all(
        period["period_status"] == "DELIVERED"
        for period in periods if period["delivery_end_date"] < "2025-12-31"
    )
    assert _counter(result.delivery_periods, "period_status") == {
        "DELIVERED": 1690, "PLANNED": 5328, "CANCELLED": 138,
    }


def test_exact_configured_contract_and_portfolio_allocations():
    result = generate()
    contracts = result.contracts

    assert _counter(contracts, "contract_type") == EXPECTED_CONTRACT_ALLOCATION
    assert _counter(contracts, "contract_status") == EXPECTED_CONTRACT_STATUSES
    assert _counter(contracts, "delivery_status") == EXPECTED_DELIVERY_STATUSES
    assert _counter(contracts, "book_id") == EXPECTED_BOOK_COUNTS
    assert _counter(contracts, "direction") == EXPECTED_DIRECTION_COUNTS
    assert _counter(contracts, "market_id") == {
        market_id: market[2] for market_id, market in EXPECTED_MARKETS.items()
    }

    open_contracts = [
        contract for contract in contracts if contract["contract_status"] == "OPEN"
    ]
    assert _counter(open_contracts, "delivery_status") == (
        EXPECTED_OPEN_DELIVERY_STATUSES
    )
    assert _counter(open_contracts, "maturity_bucket") == (
        EXPECTED_OPEN_MATURITY_BUCKETS
    )
    actual_commodities = Counter(
        EXPECTED_MARKETS[contract["market_id"]][1] for contract in contracts
    )
    assert dict(actual_commodities) == EXPECTED_COMMODITY_COUNTS

    counterparty_counts = Counter(
        contract["counterparty_id"] for contract in contracts
    )
    assert len(counterparty_counts) == 25
    assert set(counterparty_counts.values()) == {40}
    category_prefixes = {
        "CP-UTL": "UTILITY",
        "CP-PRD": "PRODUCER",
        "CP-IND": "INDUSTRIAL",
        "CP-TRD": "TRADING_HOUSE",
        "CP-FIN": "FINANCIAL",
    }
    contracts_by_category = Counter()
    for contract in contracts:
        prefix = "-".join(contract["counterparty_id"].split("-")[:2])
        contracts_by_category[category_prefixes[prefix]] += 1
    assert dict(contracts_by_category) == {
        category: count * 40
        for category, count in EXPECTED_COUNTERPARTY_CATEGORIES.items()
    }


def test_common_fields_references_enumerations_and_units_are_valid():
    result = generate()
    required_fields = {
        "contract_id",
        "portfolio_id",
        "book_id",
        "strategy",
        "contract_type",
        "contract_status",
        "delivery_status",
        "direction",
        "market_id",
        "counterparty_id",
        "trade_date",
        "delivery_start_month",
        "delivery_end_month",
        "nominal_period_quantity_mwh",
        "quantity_unit",
        "price_currency",
        "price_unit",
        "reporting_currency",
        "maturity_bucket",
        "risk_inclusion_flag",
        "valuation_inclusion_flag",
        "hedge_designation",
        "hedge_relationship_id",
        "termination_date",
        "type_terms",
    }
    allowed_types = set(EXPECTED_CONTRACT_ALLOCATION)
    allowed_statuses = set(EXPECTED_CONTRACT_STATUSES)
    allowed_delivery = set(EXPECTED_DELIVERY_STATUSES)

    for contract in result.contracts:
        assert required_fields <= contract.keys()
        assert contract["portfolio_id"] == CONFIG.portfolio_id
        assert contract["book_id"] in EXPECTED_BOOK_COUNTS
        assert contract["contract_type"] in allowed_types
        assert contract["contract_status"] in allowed_statuses
        assert contract["delivery_status"] in allowed_delivery
        assert contract["direction"] in EXPECTED_DIRECTION_COUNTS
        assert contract["market_id"] in EXPECTED_MARKETS
        assert contract["quantity_unit"] == "MWh"
        assert contract["price_currency"] == "EUR"
        assert contract["price_unit"] == "EUR/MWh"
        assert contract["reporting_currency"] == "CHF"
        assert contract["strategy"]
        assert contract["nominal_period_quantity_mwh"] > 0


def test_trade_delivery_expiry_settlement_and_lifecycle_dates_are_consistent():
    result = generate()
    contracts_by_id = {
        contract["contract_id"]: contract for contract in result.contracts
    }
    periods_by_contract = {}
    for period in result.delivery_periods:
        periods_by_contract.setdefault(period["contract_id"], []).append(period)
    settlements_by_contract = {}
    for settlement in result.settlement_periods:
        settlements_by_contract.setdefault(settlement["contract_id"], []).append(
            settlement
        )

    for contract in result.contracts:
        trade = date.fromisoformat(contract["trade_date"])
        start = date.fromisoformat(contract["delivery_start_month"])
        end = date.fromisoformat(contract["delivery_end_month"])
        assert trade.weekday() < 5
        assert trade < start <= end
        assert trade <= CONFIG.valuation_date
        assert len(periods_by_contract[contract["contract_id"]]) == len(
            settlements_by_contract[contract["contract_id"]]
        )

        if contract["contract_status"] == "OPEN":
            if contract["delivery_status"] == "PRE_DELIVERY":
                assert start > CONFIG.valuation_date
            else:
                assert start <= CONFIG.valuation_date < end
            maturity = _month_offset(
                date(CONFIG.valuation_date.year, CONFIG.valuation_date.month, 1),
                end,
            )
            if contract["maturity_bucket"] == "0-3_MONTHS":
                assert 0 <= maturity <= 3
            elif contract["maturity_bucket"] == "4-12_MONTHS":
                assert 4 <= maturity <= 12
            else:
                assert 13 <= maturity <= 24
        elif contract["contract_status"] in {"SETTLED", "EXPIRED"}:
            assert contract["delivery_status"] == "COMPLETED"
            assert end <= date(CONFIG.valuation_date.year, CONFIG.valuation_date.month, 1)
        else:
            assert contract["delivery_status"] == "NOT_APPLICABLE"
            terminated = date.fromisoformat(contract["termination_date"])
            assert trade <= terminated <= CONFIG.valuation_date

        for period, settlement in zip(
            sorted(
                periods_by_contract[contract["contract_id"]],
                key=lambda row: row["delivery_month"],
            ),
            sorted(
                settlements_by_contract[contract["contract_id"]],
                key=lambda row: row["delivery_month"],
            ),
            strict=True,
        ):
            month = date.fromisoformat(period["delivery_month"])
            month_end = date(
                month.year,
                month.month,
                (date(month.year + (month.month == 12), month.month % 12 + 1, 1)
                 - timedelta(days=1)).day,
            )
            due = date.fromisoformat(settlement["settlement_due_date"])
            assert period["delivery_start_date"] == period["delivery_month"]
            assert period["delivery_end_date"] == month_end.isoformat()
            assert due == _fifth_weekday_after(month_end)
            assert due.weekday() < 5
            assert settlement["contract_id"] == period["contract_id"]
            assert settlement["delivery_month"] == period["delivery_month"]

        terms = contract["type_terms"]
        if contract["contract_type"] in {"EUROPEAN_CALL", "EUROPEAN_PUT"}:
            expiry = date.fromisoformat(terms["expiry_date"])
            assert trade < expiry < start
            assert expiry.weekday() < 5
            if contract["contract_status"] == "OPEN":
                assert expiry > CONFIG.valuation_date


def test_inclusion_flags_follow_open_status_and_hedge_metadata_is_consistent():
    result = generate()

    for contract in result.contracts:
        is_open = contract["contract_status"] == "OPEN"
        assert contract["risk_inclusion_flag"] == int(is_open)
        assert contract["valuation_inclusion_flag"] == int(is_open)
        assert contract["hedge_designation"] == "NONE"
        assert contract["hedge_relationship_id"] is None
    assert result.hedge_relationships == []


def test_type_specific_fields_are_only_populated_for_applicable_contracts():
    result = generate()
    expected_fields = {
        "FIXED_PRICE_FORWARD": {"fixed_price_eur_mwh"},
        "FLOATING_PRICE": {
            "reference_market_id",
            "reset_frequency",
            "spread_eur_mwh",
        },
        "COMMODITY_SWAP": {
            "fixed_price_eur_mwh",
            "floating_market_id",
            "payment_frequency",
        },
        "EUROPEAN_CALL": {
            "option_right",
            "exercise_style",
            "strike_eur_mwh",
            "expiry_date",
            "settlement_style",
            "synthetic_premium_eur_mwh",
        },
        "EUROPEAN_PUT": {
            "option_right",
            "exercise_style",
            "strike_eur_mwh",
            "expiry_date",
            "settlement_style",
            "synthetic_premium_eur_mwh",
        },
        "SHAPED": {"profile_code"},
        "VOLUME_FLEXIBLE": {
            "minimum_quantity_mwh",
            "maximum_quantity_mwh",
            "nomination_frequency",
            "nomination_notice_days",
            "swing_limit_mwh",
        },
        "TAKE_OR_PAY": {
            "minimum_take_quantity_mwh",
            "take_or_pay_fraction",
            "shortfall_price_eur_mwh",
            "make_up_allowed",
            "make_up_period_months",
        },
        "LOCATION_BASIS": {
            "source_market_id",
            "target_market_id",
            "basis_spread_eur_mwh",
        },
    }

    for contract in result.contracts:
        assert set(contract["type_terms"]) == (
            expected_fields[contract["contract_type"]] | {"contract_id"}
        )
        assert contract["type_terms"]["contract_id"] == contract["contract_id"]


def test_prices_quantities_options_flex_take_or_pay_and_basis_terms_are_valid():
    result = generate()
    weights_by_contract_month = {}
    for weight in result.shape_weights:
        key = (weight["contract_id"], weight["delivery_month"])
        weights_by_contract_month.setdefault(key, []).append(weight["volume_weight"])

    for contract in result.contracts:
        terms = contract["type_terms"]
        contract_type = contract["contract_type"]
        nominal = contract["nominal_period_quantity_mwh"]
        if contract_type in {"FIXED_PRICE_FORWARD", "COMMODITY_SWAP"}:
            assert terms["fixed_price_eur_mwh"] > 0
        if contract_type in {"EUROPEAN_CALL", "EUROPEAN_PUT"}:
            assert terms["option_right"] in {"CALL", "PUT"}
            assert terms["exercise_style"] == "EUROPEAN"
            assert terms["strike_eur_mwh"] > 0
            assert terms["synthetic_premium_eur_mwh"] >= 0
            assert terms["settlement_style"] in {"CASH", "PHYSICAL"}
        if contract_type == "VOLUME_FLEXIBLE":
            assert 0 < terms["minimum_quantity_mwh"] <= nominal
            assert nominal <= terms["maximum_quantity_mwh"]
            assert terms["swing_limit_mwh"] >= 0
            assert terms["nomination_notice_days"] >= 0
        if contract_type == "TAKE_OR_PAY":
            assert 0 < terms["minimum_take_quantity_mwh"] <= nominal
            assert 0 <= terms["take_or_pay_fraction"] <= 1
            assert terms["shortfall_price_eur_mwh"] >= 0
            if terms["make_up_allowed"]:
                assert terms["make_up_period_months"] > 0
            else:
                assert terms["make_up_period_months"] is None
        if contract_type == "LOCATION_BASIS":
            source = terms["source_market_id"]
            target = terms["target_market_id"]
            assert source == contract["market_id"]
            assert source != target
            assert EXPECTED_MARKETS[source][1] == EXPECTED_MARKETS[target][1]

    for period in result.delivery_periods:
        assert period["quantity_mwh"] > 0
    shaped_ids = {
        contract["contract_id"]
        for contract in result.contracts
        if contract["contract_type"] == "SHAPED"
    }
    assert {contract_id for contract_id, _ in weights_by_contract_month} <= shaped_ids
    assert all(
        len(weights) == 3 and abs(sum(weights) - 1.0) < 1e-12
        for weights in weights_by_contract_month.values()
    )


def test_generator_is_deterministic_and_reproducible():
    assert generate() == generate()
