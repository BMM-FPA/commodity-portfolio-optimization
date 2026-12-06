"""Deterministic Stage 3 synthetic contract and schedule generation."""

from __future__ import annotations

from calendar import monthrange
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TypedDict

import numpy as np
from numpy.random import Generator, PCG64

from commodity_analytics.stage3_config import Stage3Config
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
    validate_contract_delivery_state,
    validate_inclusion_flags,
)


GENERATOR_VERSION = "stage3-contracts-1.0"
TRADE_DATE_START = date(2023, 1, 2)
COUNTERPARTY_IDS = {
    category: tuple(
        f"{prefix}-{index:02d}"
        for index in range(1, 6)
    )
    for category, prefix in (
        ("UTILITY", "CP-UTL"),
        ("PRODUCER", "CP-PRD"),
        ("INDUSTRIAL", "CP-IND"),
        ("TRADING_HOUSE", "CP-TRD"),
        ("FINANCIAL", "CP-FIN"),
    )
}
BOOK_STRATEGIES = {
    "BOOK-STRATEGIC-FORWARD": "STRATEGIC_FORWARD",
    "BOOK-TACTICAL-TRADING": "TACTICAL_TRADING",
    "BOOK-STRUCTURED-OPTIONALITY": "STRUCTURED_OPTIONALITY",
    "BOOK-BASIS-CROSS-MARKET": "BASIS_CROSS_MARKET",
    "BOOK-HEDGE": "HEDGE_BOOK",
}
TYPE_PREFIXES = {
    "FIXED_PRICE_FORWARD": "FPF",
    "FLOATING_PRICE": "FLT",
    "COMMODITY_SWAP": "SWP",
    "EUROPEAN_CALL": "CAL",
    "EUROPEAN_PUT": "PUT",
    "SHAPED": "SHP",
    "VOLUME_FLEXIBLE": "VFX",
    "TAKE_OR_PAY": "TOP",
    "LOCATION_BASIS": "LBS",
}
MARKET_BASE_PRICES = {
    "APN": 76.0,
    "APS": 62.0,
    "HGG": 41.0,
    "AGH": 35.0,
}


class ContractRow(TypedDict):
    contract_id: str
    portfolio_id: str
    book_id: str
    strategy: str
    contract_type: str
    contract_status: str
    delivery_status: str
    direction: str
    market_id: str
    counterparty_id: str
    trade_date: str
    delivery_start_month: str
    delivery_end_month: str
    nominal_period_quantity_mwh: float
    quantity_unit: str
    price_currency: str
    price_unit: str
    reporting_currency: str
    maturity_bucket: str
    risk_inclusion_flag: int
    valuation_inclusion_flag: int
    hedge_designation: str
    hedge_relationship_id: str | None
    termination_date: str | None
    type_terms: dict[str, object]


class DeliveryPeriodRow(TypedDict):
    contract_id: str
    delivery_month: str
    delivery_start_date: str
    delivery_end_date: str
    quantity_mwh: float
    period_status: str


class SettlementPeriodRow(TypedDict):
    contract_id: str
    delivery_month: str
    settlement_due_date: str
    settlement_status: str


class ShapeWeightRow(TypedDict):
    contract_id: str
    delivery_month: str
    profile_block: str
    volume_weight: float


class HedgeRelationshipRow(TypedDict):
    hedge_relationship_id: str
    portfolio_id: str
    relationship_type: str
    description: str


@dataclass(frozen=True)
class GeneratedPortfolio:
    """Generated contracts and normalized rows ready for Stage 3 persistence."""

    contracts: list[ContractRow]
    delivery_periods: list[DeliveryPeriodRow]
    settlement_periods: list[SettlementPeriodRow]
    shape_weights: list[ShapeWeightRow]
    hedge_relationships: list[HedgeRelationshipRow]


def _month_ordinal(year: int, month: int) -> int:
    return year * 12 + month - 1


def _month_from_ordinal(ordinal: int) -> date:
    year, month_zero_indexed = divmod(ordinal, 12)
    return date(year, month_zero_indexed + 1, 1)


def _month_offset(start_month: date, end_month: date) -> int:
    return _month_ordinal(end_month.year, end_month.month) - _month_ordinal(
        start_month.year, start_month.month
    )


def _business_days(start: date, end: date) -> list[date]:
    if end < start:
        return []
    return [
        start + timedelta(days=offset)
        for offset in range((end - start).days + 1)
        if (start + timedelta(days=offset)).weekday() < 5
    ]


def _choose_business_day(rng: Generator, start: date, end: date) -> date:
    candidates = _business_days(start, end)
    if not candidates:
        raise ValueError(f"No weekday available between {start} and {end}")
    return candidates[int(rng.integers(0, len(candidates)))]


def _shuffled_values(
    rng: Generator,
    values_by_count: dict[str, int],
) -> list[str]:
    values = [
        value
        for value, count in values_by_count.items()
        for _ in range(count)
    ]
    rng.shuffle(values)
    return values


def _counterparty_assignments(config: Stage3Config) -> list[str]:
    rng: Generator = Generator(PCG64(config.seeds["counterparty_seed"]))
    assignments = [
        counterparty_id
        for category in EXPECTED_COUNTERPARTY_CATEGORIES
        for counterparty_id in COUNTERPARTY_IDS[category]
        for _ in range(
            config.expected_contract_count // 25
        )
    ]
    rng.shuffle(assignments)
    return assignments


def _contract_type_statuses(
    contract_types: list[str],
    rng: Generator,
) -> list[str]:
    """Keep 128 options open and assign their open status before other contracts."""
    statuses = [""] * len(contract_types)
    option_indices = [
        index
        for index, contract_type in enumerate(contract_types)
        if contract_type in {"EUROPEAN_CALL", "EUROPEAN_PUT"}
    ]
    rng.shuffle(option_indices)
    open_options = option_indices[:128]
    for index in open_options:
        statuses[index] = "OPEN"

    non_option_open_count = (
        EXPECTED_CONTRACT_STATUSES["OPEN"] - len(open_options)
    )
    non_option_indices = [
        index
        for index, contract_type in enumerate(contract_types)
        if contract_type not in {"EUROPEAN_CALL", "EUROPEAN_PUT"}
    ]
    rng.shuffle(non_option_indices)
    for index in non_option_indices[:non_option_open_count]:
        statuses[index] = "OPEN"

    closed_counts = {
        "SETTLED": EXPECTED_CONTRACT_STATUSES["SETTLED"],
        "EXPIRED": EXPECTED_CONTRACT_STATUSES["EXPIRED"],
        "TERMINATED": EXPECTED_CONTRACT_STATUSES["TERMINATED"],
    }
    remaining_options = [index for index in option_indices if statuses[index] == ""]
    rng.shuffle(remaining_options)
    option_closed_counts = {
        "SETTLED": 20,
        "EXPIRED": 8,
        "TERMINATED": 4,
    }
    for status, count in option_closed_counts.items():
        for index in remaining_options[:count]:
            statuses[index] = status
        del remaining_options[:count]
        closed_counts[status] -= count

    remaining_non_options = [
        index for index in non_option_indices if statuses[index] == ""
    ]
    rng.shuffle(remaining_non_options)
    cursor = 0
    for status, count in closed_counts.items():
        for index in remaining_non_options[cursor : cursor + count]:
            statuses[index] = status
        cursor += count

    if any(not status for status in statuses):
        raise ValueError("Contract status allocation did not cover all contracts")
    return statuses


def _delivery_statuses(
    contract_types: list[str],
    contract_statuses: list[str],
    rng: Generator,
) -> list[str]:
    statuses = [""] * len(contract_types)
    open_options = [
        index
        for index, (contract_type, contract_status) in enumerate(
            zip(contract_types, contract_statuses, strict=True)
        )
        if contract_type in {"EUROPEAN_CALL", "EUROPEAN_PUT"}
        and contract_status == "OPEN"
    ]
    for index in open_options:
        statuses[index] = "PRE_DELIVERY"

    other_open = [
        index
        for index, status in enumerate(contract_statuses)
        if status == "OPEN" and statuses[index] == ""
    ]
    rng.shuffle(other_open)
    remaining_pre_delivery = (
        EXPECTED_OPEN_DELIVERY_STATUSES["PRE_DELIVERY"] - len(open_options)
    )
    for index in other_open[:remaining_pre_delivery]:
        statuses[index] = "PRE_DELIVERY"
    for index in other_open[remaining_pre_delivery:]:
        statuses[index] = "IN_DELIVERY"

    for index, status in enumerate(contract_statuses):
        if status in {"SETTLED", "EXPIRED"}:
            statuses[index] = "COMPLETED"
        elif status == "TERMINATED":
            statuses[index] = "NOT_APPLICABLE"
    return statuses


def _maturity_buckets(contract_statuses: list[str], rng: Generator) -> list[str]:
    values = ["NOT_APPLICABLE"] * len(contract_statuses)
    open_indices = [
        index
        for index, status in enumerate(contract_statuses)
        if status == "OPEN"
    ]
    rng.shuffle(open_indices)
    buckets = [
        bucket
        for bucket, count in EXPECTED_OPEN_MATURITY_BUCKETS.items()
        for _ in range(count)
    ]
    rng.shuffle(buckets)
    for index, bucket in zip(open_indices, buckets, strict=True):
        values[index] = bucket
    return values


def _book_assignments(config: Stage3Config, rng: Generator) -> list[str]:
    values = [
        book_id
        for book_id, count in EXPECTED_BOOK_COUNTS.items()
        for _ in range(count)
    ]
    rng.shuffle(values)
    return values


def _market_assignments(config: Stage3Config, rng: Generator) -> list[str]:
    values = [
        market_id
        for market_id, (_, _, count) in EXPECTED_MARKETS.items()
        for _ in range(count)
    ]
    rng.shuffle(values)
    return values


def _dates_for_contract(
    *,
    config: Stage3Config,
    rng: Generator,
    contract_status: str,
    delivery_status: str,
    maturity_bucket: str,
    contract_type: str,
) -> tuple[date, date, date, str | None, date | None]:
    valuation_date = config.valuation_date
    valuation_month = date(valuation_date.year, valuation_date.month, 1)
    termination_date: date | None = None

    if contract_status == "OPEN":
        low_offset, high_offset = {
            "0-3_MONTHS": (1, 3),
            "4-12_MONTHS": (4, 12),
            "13-24_MONTHS": (13, 24),
        }[maturity_bucket]
        if contract_type in {"EUROPEAN_CALL", "EUROPEAN_PUT"}:
            low_offset = max(low_offset, 2)
        end_offset = int(rng.integers(low_offset, high_offset + 1))
        end_month = _month_from_ordinal(
            _month_ordinal(valuation_month.year, valuation_month.month)
            + end_offset
        )
        if delivery_status == "PRE_DELIVERY":
            latest_start_offset = min(end_offset, 12)
            start_offset = int(rng.integers(1, latest_start_offset + 1))
            if contract_type in {"EUROPEAN_CALL", "EUROPEAN_PUT"}:
                start_offset = max(start_offset, 2)
            start_month = _month_from_ordinal(
                _month_ordinal(valuation_month.year, valuation_month.month)
                + start_offset
            )
        else:
            start_offset = int(rng.integers(1, 4))
            start_month = _month_from_ordinal(
                _month_ordinal(valuation_month.year, valuation_month.month)
                - start_offset
            )
    elif contract_status in {"SETTLED", "EXPIRED"}:
        if contract_status == "SETTLED":
            end_month = _month_from_ordinal(
                _month_ordinal(valuation_month.year, valuation_month.month)
                - int(rng.integers(2, 3))
            )
        else:
            end_month = valuation_month
        duration = int(rng.integers(1, 7))
        start_month = _month_from_ordinal(
            _month_ordinal(end_month.year, end_month.month) - duration
        )
    else:
        start_month = _month_from_ordinal(
            _month_ordinal(valuation_month.year, valuation_month.month)
            + int(rng.integers(1, 13))
        )
        end_month = _month_from_ordinal(
            _month_ordinal(start_month.year, start_month.month)
            + int(rng.integers(0, 7))
        )

    trade_latest = min(valuation_date - timedelta(days=1), start_month - timedelta(days=1))
    trade_date = _choose_business_day(rng, TRADE_DATE_START, trade_latest)

    if contract_status == "TERMINATED":
        termination_date = _choose_business_day(
            rng,
            trade_date + timedelta(days=1),
            valuation_date,
        )

    expiry_date: date | None = None
    if contract_type in {"EUROPEAN_CALL", "EUROPEAN_PUT"}:
        expiry_earliest = trade_date + timedelta(days=1)
        expiry_latest = start_month - timedelta(days=1)
        if contract_status == "OPEN":
            expiry_earliest = max(
                expiry_earliest,
                valuation_date + timedelta(days=1),
            )
        expiry_date = _choose_business_day(
            rng,
            expiry_earliest,
            expiry_latest,
        )

    return trade_date, start_month, end_month, (
        expiry_date.isoformat() if expiry_date else None
    ), termination_date


def _fifth_weekday_after(month: date) -> date:
    last_day = date(month.year, month.month, monthrange(month.year, month.month)[1])
    current = last_day
    weekday_count = 0
    while weekday_count < 5:
        current += timedelta(days=1)
        if current.weekday() < 5:
            weekday_count += 1
    return current


def _contract_terms(
    *,
    contract_id: str,
    contract_type: str,
    market_id: str,
    nominal_quantity: float,
    trade_date: date,
    delivery_start_month: date,
    expiry_date: str | None,
    rng: Generator,
) -> dict[str, object]:
    base_price = MARKET_BASE_PRICES[market_id]
    if contract_type == "FIXED_PRICE_FORWARD":
        return {
            "contract_id": contract_id,
            "fixed_price_eur_mwh": round(
                base_price * float(rng.uniform(0.82, 1.18)), 4
            ),
        }
    if contract_type == "FLOATING_PRICE":
        return {
            "contract_id": contract_id,
            "reference_market_id": market_id,
            "reset_frequency": str(rng.choice(["DAILY", "MONTHLY", "QUARTERLY"])),
            "spread_eur_mwh": round(float(rng.uniform(-8.0, 8.0)), 4),
        }
    if contract_type == "COMMODITY_SWAP":
        return {
            "contract_id": contract_id,
            "fixed_price_eur_mwh": round(
                base_price * float(rng.uniform(0.85, 1.15)), 4
            ),
            "floating_market_id": market_id,
            "payment_frequency": str(rng.choice(["MONTHLY", "QUARTERLY"])),
        }
    if contract_type in {"EUROPEAN_CALL", "EUROPEAN_PUT"}:
        if expiry_date is None:
            raise ValueError("Option contract is missing expiry_date")
        return {
            "contract_id": contract_id,
            "option_right": "CALL" if contract_type == "EUROPEAN_CALL" else "PUT",
            "exercise_style": "EUROPEAN",
            "strike_eur_mwh": round(
                base_price * float(rng.uniform(0.8, 1.2)), 4
            ),
            "expiry_date": expiry_date,
            "settlement_style": str(rng.choice(["CASH", "PHYSICAL"])),
            "synthetic_premium_eur_mwh": round(
                base_price * float(rng.uniform(0.005, 0.12)), 4
            ),
        }
    if contract_type == "SHAPED":
        return {
            "contract_id": contract_id,
            "profile_code": str(
                rng.choice(["BASELOAD", "PEAK", "OFFPEAK", "CUSTOM"])
            ),
        }
    if contract_type == "VOLUME_FLEXIBLE":
        minimum = round(nominal_quantity * float(rng.uniform(0.5, 0.8)), 4)
        maximum = round(nominal_quantity * float(rng.uniform(1.2, 1.8)), 4)
        return {
            "contract_id": contract_id,
            "minimum_quantity_mwh": minimum,
            "maximum_quantity_mwh": max(maximum, nominal_quantity),
            "nomination_frequency": str(
                rng.choice(["DAILY", "WEEKLY", "MONTHLY"])
            ),
            "nomination_notice_days": int(rng.integers(1, 15)),
            "swing_limit_mwh": round(
                (maximum - minimum) * float(rng.uniform(0.25, 1.0)), 4
            ),
        }
    if contract_type == "TAKE_OR_PAY":
        make_up_allowed = int(rng.integers(0, 2))
        return {
            "contract_id": contract_id,
            "minimum_take_quantity_mwh": round(
                nominal_quantity * float(rng.uniform(0.5, 0.9)), 4
            ),
            "take_or_pay_fraction": round(float(rng.uniform(0.5, 1.0)), 4),
            "shortfall_price_eur_mwh": round(
                base_price * float(rng.uniform(0.0, 0.5)), 4
            ),
            "make_up_allowed": make_up_allowed,
            "make_up_period_months": (
                int(rng.integers(1, 13)) if make_up_allowed else None
            ),
        }
    if contract_type == "LOCATION_BASIS":
        same_commodity_markets = [
            candidate
            for candidate, (_, commodity, _) in EXPECTED_MARKETS.items()
            if commodity == EXPECTED_MARKETS[market_id][1]
            and candidate != market_id
        ]
        return {
            "contract_id": contract_id,
            "source_market_id": market_id,
            "target_market_id": same_commodity_markets[0],
            "basis_spread_eur_mwh": round(float(rng.uniform(-12.0, 12.0)), 4),
        }
    raise ValueError(f"Unsupported contract type: {contract_type}")


def _validate_reconciliations(
    contracts: list[ContractRow],
    counterparties: list[str],
) -> None:
    if len(contracts) != 1000:
        raise ValueError("Generated contract count must equal exactly 1,000")
    if len({contract["contract_id"] for contract in contracts}) != 1000:
        raise ValueError("Generated contract IDs must be unique")

    reconciliations = (
        ("contract_type", EXPECTED_CONTRACT_ALLOCATION),
        ("contract_status", EXPECTED_CONTRACT_STATUSES),
        ("delivery_status", EXPECTED_DELIVERY_STATUSES),
        ("book_id", EXPECTED_BOOK_COUNTS),
        ("market_id", {market: record[2] for market, record in EXPECTED_MARKETS.items()}),
        ("direction", EXPECTED_DIRECTION_COUNTS),
    )
    for field, expected in reconciliations:
        actual = dict(Counter(contract[field] for contract in contracts))
        if actual != expected:
            raise ValueError(f"Generated {field} counts do not match configuration")

    open_contracts = [
        contract for contract in contracts if contract["contract_status"] == "OPEN"
    ]
    if dict(Counter(contract["delivery_status"] for contract in open_contracts)) != (
        EXPECTED_OPEN_DELIVERY_STATUSES
    ):
        raise ValueError("Generated OPEN delivery-state counts do not match config")
    if dict(Counter(contract["maturity_bucket"] for contract in open_contracts)) != (
        EXPECTED_OPEN_MATURITY_BUCKETS
    ):
        raise ValueError("Generated OPEN maturity counts do not match config")

    commodity_counts = Counter(
        EXPECTED_MARKETS[contract["market_id"]][1] for contract in contracts
    )
    if dict(commodity_counts) != EXPECTED_COMMODITY_COUNTS:
        raise ValueError("Generated commodity counts do not match config")
    if len(counterparties) != 1000:
        raise ValueError("Counterparty assignment count does not equal contract count")
    if any(count != 40 for count in Counter(counterparties).values()):
        raise ValueError("Each of the 25 counterparties must receive 40 contracts")
    category_counts = Counter(
        counterparty_id.split("-")[1] for counterparty_id in counterparties
    )
    prefix_to_category = {
        "UTL": "UTILITY",
        "PRD": "PRODUCER",
        "IND": "INDUSTRIAL",
        "TRD": "TRADING_HOUSE",
        "FIN": "FINANCIAL",
    }
    actual_categories = {
        prefix_to_category[prefix]: count // 40
        for prefix, count in category_counts.items()
    }
    if actual_categories != EXPECTED_COUNTERPARTY_CATEGORIES:
        raise ValueError("Counterparty category counts do not match config")


def generate_contracts(config: Stage3Config) -> GeneratedPortfolio:
    """Generate an exactly reconciled portfolio and its normalized schedules."""
    if config.valuation_date != date(2025, 12, 31):
        raise ValueError("Stage 3 valuation date must be 2025-12-31")

    rng: Generator = Generator(PCG64(config.seeds["contract_seed"]))
    schedule_rng: Generator = Generator(PCG64(config.seeds["schedule_seed"]))
    counterparty_ids = _counterparty_assignments(config)

    contract_types = _shuffled_values(rng, dict(config.contract_allocation))
    contract_statuses = _contract_type_statuses(contract_types, rng)
    delivery_statuses = _delivery_statuses(
        contract_types,
        contract_statuses,
        rng,
    )
    maturity_buckets = _maturity_buckets(contract_statuses, rng)
    books = _book_assignments(config, rng)
    markets = _market_assignments(config, rng)
    directions = _shuffled_values(rng, dict(config.direction_counts))

    type_sequences = Counter()
    contracts: list[ContractRow] = []
    delivery_periods: list[DeliveryPeriodRow] = []
    settlement_periods: list[SettlementPeriodRow] = []
    shape_weights: list[ShapeWeightRow] = []

    for index, contract_type in enumerate(contract_types):
        type_sequences[contract_type] += 1
        contract_id = (
            f"ST3-{TYPE_PREFIXES[contract_type]}-{type_sequences[contract_type]:04d}"
        )
        contract_status = contract_statuses[index]
        delivery_status = delivery_statuses[index]
        maturity_bucket = maturity_buckets[index]
        market_id = markets[index]

        trade_date, start_month, end_month, expiry_date, termination_date = (
            _dates_for_contract(
                config=config,
                rng=schedule_rng,
                contract_status=contract_status,
                delivery_status=delivery_status,
                maturity_bucket=maturity_bucket,
                contract_type=contract_type,
            )
        )
        if contract_status == "OPEN":
            month_offset = _month_offset(
                date(config.valuation_date.year, config.valuation_date.month, 1),
                end_month,
            )
            expected_bucket = next(
                bucket
                for bucket, (lower, upper) in {
                    "0-3_MONTHS": (0, 3),
                    "4-12_MONTHS": (4, 12),
                    "13-24_MONTHS": (13, 24),
                }.items()
                if lower <= month_offset <= upper
            )
            if expected_bucket != maturity_bucket:
                raise ValueError("Generated delivery end does not match maturity bucket")

        validate_contract_delivery_state(
            contract_status,
            delivery_status,
            maturity_bucket,
        )
        risk_inclusion = int(contract_status == "OPEN")
        valuation_inclusion = int(contract_status == "OPEN")
        validate_inclusion_flags(
            contract_status,
            bool(risk_inclusion),
            bool(valuation_inclusion),
        )

        nominal_quantity = round(
            float(schedule_rng.uniform(100.0, 5000.0)),
            4,
        )
        terms = _contract_terms(
            contract_id=contract_id,
            contract_type=contract_type,
            market_id=market_id,
            nominal_quantity=nominal_quantity,
            trade_date=trade_date,
            delivery_start_month=start_month,
            expiry_date=expiry_date,
            rng=schedule_rng,
        )
        row: ContractRow = {
            "contract_id": contract_id,
            "portfolio_id": config.portfolio_id,
            "book_id": books[index],
            "strategy": BOOK_STRATEGIES[books[index]],
            "contract_type": contract_type,
            "contract_status": contract_status,
            "delivery_status": delivery_status,
            "direction": directions[index],
            "market_id": market_id,
            "counterparty_id": counterparty_ids[index],
            "trade_date": trade_date.isoformat(),
            "delivery_start_month": start_month.isoformat(),
            "delivery_end_month": end_month.isoformat(),
            "nominal_period_quantity_mwh": nominal_quantity,
            "quantity_unit": config.energy_unit,
            "price_currency": config.commodity_price_currency,
            "price_unit": config.commodity_price_unit,
            "reporting_currency": config.reporting_currency,
            "maturity_bucket": maturity_bucket,
            "risk_inclusion_flag": risk_inclusion,
            "valuation_inclusion_flag": valuation_inclusion,
            "hedge_designation": "NONE",
            "hedge_relationship_id": None,
            "termination_date": (
                termination_date.isoformat() if termination_date else None
            ),
            "type_terms": terms,
        }
        contracts.append(row)

        period_month = start_month
        period_count = (end_month.year - start_month.year) * 12 + (
            end_month.month - start_month.month
        ) + 1
        if period_count < 1:
            raise ValueError("Delivery period must contain at least one month")
        for period_index in range(period_count):
            month = _month_from_ordinal(
                _month_ordinal(period_month.year, period_month.month) + period_index
            )
            month_end = date(
                month.year,
                month.month,
                monthrange(month.year, month.month)[1],
            )
            if contract_type == "SHAPED":
                quantity_factor = float(
                    schedule_rng.uniform(0.75, 1.25)
                )
            else:
                quantity_factor = 1.0
            period_quantity = round(nominal_quantity * quantity_factor, 4)
            period_status = {
                "OPEN": (
                    "DELIVERED"
                    if month_end <= config.valuation_date
                    and delivery_status == "IN_DELIVERY"
                    else "PLANNED"
                ),
                "SETTLED": "DELIVERED",
                "EXPIRED": "DELIVERED",
                "TERMINATED": "CANCELLED",
            }[contract_status]
            delivery_periods.append(
                {
                    "contract_id": contract_id,
                    "delivery_month": month.isoformat(),
                    "delivery_start_date": month.isoformat(),
                    "delivery_end_date": month_end.isoformat(),
                    "quantity_mwh": period_quantity,
                    "period_status": period_status,
                }
            )
            settlement_due_date = _fifth_weekday_after(month)
            if contract_status == "OPEN":
                settlement_status = (
                    "SETTLED"
                    if period_status == "DELIVERED"
                    and settlement_due_date <= config.valuation_date
                    else "PENDING"
                )
            else:
                settlement_status = {
                    "SETTLED": "SETTLED",
                    "EXPIRED": "PENDING",
                    "TERMINATED": "CANCELLED",
                }[contract_status]
            settlement_periods.append(
                {
                    "contract_id": contract_id,
                    "delivery_month": month.isoformat(),
                    "settlement_due_date": settlement_due_date.isoformat(),
                    "settlement_status": settlement_status,
                }
            )
            if contract_type == "SHAPED":
                weights = schedule_rng.dirichlet(np.array([2.0, 1.0, 1.0]))
                for block, weight in zip(
                    ("BASELOAD", "PEAK", "OFFPEAK"),
                    weights,
                    strict=True,
                ):
                    shape_weights.append(
                        {
                            "contract_id": contract_id,
                            "delivery_month": month.isoformat(),
                            "profile_block": block,
                            "volume_weight": float(weight),
                        }
                    )

    _validate_reconciliations(contracts, counterparty_ids)
    _validate_generated_rows(
        contracts,
        delivery_periods,
        settlement_periods,
        shape_weights,
        config,
    )
    return GeneratedPortfolio(
        contracts=contracts,
        delivery_periods=delivery_periods,
        settlement_periods=settlement_periods,
        shape_weights=shape_weights,
        hedge_relationships=[],
    )


def _validate_generated_rows(
    contracts: list[ContractRow],
    delivery_periods: list[DeliveryPeriodRow],
    settlement_periods: list[SettlementPeriodRow],
    shape_weights: list[ShapeWeightRow],
    config: Stage3Config,
) -> None:
    periods_by_contract: dict[str, list[DeliveryPeriodRow]] = {}
    for period in delivery_periods:
        periods_by_contract.setdefault(period["contract_id"], []).append(period)
    settlements_by_contract: dict[str, list[SettlementPeriodRow]] = {}
    for settlement in settlement_periods:
        settlements_by_contract.setdefault(settlement["contract_id"], []).append(
            settlement
        )

    weights_by_period: dict[tuple[str, str], list[float]] = {}
    for weight in shape_weights:
        weights_by_period.setdefault(
            (weight["contract_id"], weight["delivery_month"]),
            [],
        ).append(weight["volume_weight"])

    for contract in contracts:
        trade_date = date.fromisoformat(contract["trade_date"])
        start_month = date.fromisoformat(contract["delivery_start_month"])
        end_month = date.fromisoformat(contract["delivery_end_month"])
        if not (
            TRADE_DATE_START <= trade_date <= config.valuation_date
            and trade_date.weekday() < 5
            and trade_date < start_month
        ):
            raise ValueError("Generated trade date is invalid")
        if start_month > end_month:
            raise ValueError("Generated delivery range is invalid")
        if contract["contract_status"] == "OPEN":
            if contract["delivery_status"] == "PRE_DELIVERY":
                if start_month <= config.valuation_date:
                    raise ValueError("PRE_DELIVERY contract starts on/before valuation")
            elif not (
                start_month <= config.valuation_date < end_month
            ):
                raise ValueError("IN_DELIVERY contract is not active on valuation date")
        elif contract["contract_status"] in {"SETTLED", "EXPIRED"}:
            if end_month > date(config.valuation_date.year, config.valuation_date.month, 1):
                raise ValueError("Completed contract ends after valuation month")
        elif contract["termination_date"] is None:
            raise ValueError("TERMINATED contract is missing termination date")

        if contract["nominal_period_quantity_mwh"] <= 0:
            raise ValueError("Contract nominal quantity must be positive")
        terms = contract["type_terms"]
        contract_type = contract["contract_type"]
        expected_terms = {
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
        }[contract_type]
        if set(terms) != expected_terms | {"contract_id"}:
            raise ValueError("Type-specific fields do not match contract type")
        if terms["contract_id"] != contract["contract_id"]:
            raise ValueError("Type-specific terms reference a different contract")

        if contract_type in {"FIXED_PRICE_FORWARD", "COMMODITY_SWAP"}:
            if float(terms["fixed_price_eur_mwh"]) <= 0:
                raise ValueError("Fixed contract price must be positive")
        if contract_type in {"EUROPEAN_CALL", "EUROPEAN_PUT"}:
            expiry = date.fromisoformat(str(terms["expiry_date"]))
            if not (trade_date < expiry < start_month) or expiry.weekday() >= 5:
                raise ValueError("Option expiry must be a weekday between trade and delivery")
            if contract["contract_status"] == "OPEN" and expiry <= config.valuation_date:
                raise ValueError("OPEN option expiry must be after valuation date")
            if terms["option_right"] != (
                "CALL" if contract_type == "EUROPEAN_CALL" else "PUT"
            ):
                raise ValueError("Option right does not match contract type")
            if float(terms["strike_eur_mwh"]) <= 0:
                raise ValueError("Option strike must be positive")
            if float(terms["synthetic_premium_eur_mwh"]) < 0:
                raise ValueError("Synthetic option premium cannot be negative")
        if contract_type == "VOLUME_FLEXIBLE":
            minimum = float(terms["minimum_quantity_mwh"])
            maximum = float(terms["maximum_quantity_mwh"])
            nominal = contract["nominal_period_quantity_mwh"]
            if not minimum <= nominal <= maximum:
                raise ValueError("Flexible contract nominal quantity is out of bounds")
        if contract_type == "TAKE_OR_PAY":
            if float(terms["minimum_take_quantity_mwh"]) > (
                contract["nominal_period_quantity_mwh"]
            ):
                raise ValueError("Take-or-pay minimum exceeds nominal quantity")
        if contract_type == "LOCATION_BASIS":
            source = str(terms["source_market_id"])
            target = str(terms["target_market_id"])
            if source != contract["market_id"] or source == target:
                raise ValueError("Location-basis markets are inconsistent")
            if EXPECTED_MARKETS[source][1] != EXPECTED_MARKETS[target][1]:
                raise ValueError("Location-basis markets must share a commodity")

        if contract["hedge_designation"] == "NONE":
            if contract["hedge_relationship_id"] is not None:
                raise ValueError("Undesignated contract cannot have a hedge relationship")
        elif contract["hedge_relationship_id"] is None:
            raise ValueError("Designated contract requires a hedge relationship")

        periods = periods_by_contract[contract["contract_id"]]
        settlements = settlements_by_contract[contract["contract_id"]]
        if len(periods) != len(settlements):
            raise ValueError("Each delivery period requires a settlement period")
        if any(period["quantity_mwh"] <= 0 for period in periods):
            raise ValueError("Delivery quantities must be positive")
        for settlement in settlements:
            due_date = date.fromisoformat(settlement["settlement_due_date"])
            if due_date.weekday() >= 5:
                raise ValueError("Settlement due date must be a weekday")
        if contract_type == "SHAPED":
            for period in periods:
                weights = weights_by_period.get(
                    (contract["contract_id"], period["delivery_month"]),
                    [],
                )
                if len(weights) != 3 or not np.isclose(sum(weights), 1.0):
                    raise ValueError("Shaped monthly weights must sum to one")
        elif any(
            contract["contract_id"] == weight["contract_id"]
            for weight in shape_weights
        ):
            raise ValueError("Only shaped contracts may have shape weights")

    if len(periods_by_contract) != len(contracts):
        raise ValueError("Every contract must have delivery periods")
