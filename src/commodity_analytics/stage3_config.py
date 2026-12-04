"""Typed Stage 3.1 configuration loading and validation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import tomllib

from commodity_analytics.stage3_rules import validate_stage3_configuration


@dataclass(frozen=True)
class Stage3Config:
    stage: str
    configuration_version: str
    valuation_date: date
    portfolio_id: str
    reporting_currency: str
    energy_unit: str
    commodity_price_currency: str
    commodity_price_unit: str
    expected_contract_count: int
    contract_allocation: Mapping[str, int]
    contract_status_counts: Mapping[str, int]
    delivery_status_counts: Mapping[str, int]
    open_delivery_status_counts: Mapping[str, int]
    open_maturity_bucket_counts: Mapping[str, int]
    book_counts: Mapping[str, int]
    market_counts: Mapping[str, int]
    commodity_counts: Mapping[str, int]
    direction_counts: Mapping[str, int]
    counterparty_category_counts: Mapping[str, int]
    seeds: Mapping[str, int]


def _table(data: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = data.get(key)
    if not isinstance(value, Mapping):
        raise ValueError(f"{key} must be a TOML table")
    return value


def _counts(data: Mapping[str, object], key: str) -> dict[str, int]:
    table = _table(data, key)
    if any(
        isinstance(value, bool) or not isinstance(value, int)
        for value in table.values()
    ):
        raise ValueError(f"{key} values must be integers")
    return {str(name): int(value) for name, value in table.items()}


def _reference_counts(data: Mapping[str, object], key: str) -> dict[str, int]:
    records = data.get(key)
    if not isinstance(records, list) or any(
        not isinstance(record, Mapping) for record in records
    ):
        raise ValueError(f"{key} must be an array of TOML tables")
    return {
        str(record["book_id"] if key == "books" else record["market_id"]):
        int(record["expected_contract_count"])
        for record in records
    }


def load_stage3_config(
    stage3_path: str | Path,
    seeds_path: str | Path,
) -> Stage3Config:
    """Load Stage 3.1 configuration and reject unapproved allocations."""
    with Path(stage3_path).open("rb") as file:
        stage = tomllib.load(file)
    with Path(seeds_path).open("rb") as file:
        seed_document = tomllib.load(file)

    validate_stage3_configuration(stage, seed_document)
    portfolio = _table(stage, "portfolio")
    units = _table(stage, "units")
    expected_counts = _table(stage, "expected_counts")
    seeds = _table(seed_document, "seeds")

    return Stage3Config(
        stage=str(stage["stage"]),
        configuration_version=str(stage["configuration_version"]),
        valuation_date=date.fromisoformat(str(stage["valuation_date"])),
        portfolio_id=str(portfolio["portfolio_id"]),
        reporting_currency=str(portfolio["reporting_currency"]),
        energy_unit=str(units["energy"]),
        commodity_price_currency=str(units["commodity_price_currency"]),
        commodity_price_unit=str(units["commodity_price"]),
        expected_contract_count=int(expected_counts["contracts"]),
        contract_allocation=_counts(stage, "contract_allocation"),
        contract_status_counts=_counts(stage, "contract_status_counts"),
        delivery_status_counts=_counts(stage, "delivery_status_counts"),
        open_delivery_status_counts=_counts(stage, "open_delivery_status_counts"),
        open_maturity_bucket_counts=_counts(stage, "open_maturity_bucket_counts"),
        book_counts=_reference_counts(stage, "books"),
        market_counts=_reference_counts(stage, "markets"),
        commodity_counts=_counts(stage, "commodity_counts"),
        direction_counts=_counts(stage, "direction_counts"),
        counterparty_category_counts=_counts(stage, "counterparty_categories"),
        seeds={key: int(seeds[key]) for key in (
            "contract_seed",
            "schedule_seed",
            "counterparty_seed",
        )},
    )
