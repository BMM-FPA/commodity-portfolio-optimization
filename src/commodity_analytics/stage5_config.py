"""Typed Stage 5A exposure-foundation configuration loading."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import MappingProxyType
import tomllib

from commodity_analytics.stage3_config import load_stage3_config
from commodity_analytics.stage4_2_config import load_stage4_2_config


EXPECTED_AGGREGATION_LEVELS = {
    "portfolio": "PORTFOLIO",
    "book": "BOOK",
    "commodity": "COMMODITY",
    "market": "MARKET",
    "direction": "DIRECTION",
    "contract_status": "CONTRACT_STATUS",
}
EXPECTED_COVERAGE_STATUSES = {
    "FULL": "FULL",
    "PARTIAL": "PARTIAL",
    "FAILED": "FAILED",
}


@dataclass(frozen=True)
class Stage5AConfig:
    stage: str
    configuration_version: str
    valuation_date: date
    portfolio_id: str
    reporting_currency: str
    energy_unit: str
    commodity_price_currency: str
    commodity_price_unit: str
    fx_quote_convention: str
    net_quantity_sign: str
    valuation_currency: str
    aggregation_levels: Mapping[str, str]
    coverage_statuses: Mapping[str, str]


def _table(data: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = data.get(key)
    if not isinstance(value, Mapping):
        raise ValueError(f"{key} must be a TOML table")
    return value


def _string(data: Mapping[str, object], key: str, section: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{section}.{key} must be a non-empty string")
    return value


def _mapping(
    data: Mapping[str, object],
    key: str,
    expected: Mapping[str, str],
) -> Mapping[str, str]:
    table = _table(data, key)
    actual = {str(name): str(value) for name, value in table.items()}
    if actual != dict(expected):
        raise ValueError(f"{key} differs from the approved Stage 5A policy")
    return MappingProxyType(actual)


def load_stage5a_config(
    stage5_path: str | Path,
    stage4_2_path: str | Path,
    stage4_1_path: str | Path,
    stage3_path: str | Path,
    seeds_path: str | Path,
) -> Stage5AConfig:
    """Load Stage 5A exposure policy and validate upstream consistency."""
    with Path(stage5_path).open("rb") as file:
        data = tomllib.load(file)

    if data.get("stage") != "5A":
        raise ValueError("Stage 5A configuration stage must be 5A")
    if data.get("configuration_version") != "stage5a-1.0":
        raise ValueError("Unsupported Stage 5A configuration version")

    try:
        valuation_date = date.fromisoformat(
            _string(data, "valuation_date", "root")
        )
    except ValueError as error:
        raise ValueError("valuation_date must be an ISO-8601 date") from error

    portfolio = _table(data, "portfolio")
    units = _table(data, "units")
    exposure_policy = _table(data, "exposure_policy")

    stage3 = load_stage3_config(stage3_path, seeds_path)
    stage4_1 = load_stage4_2_config(
        stage4_2_path,
        stage4_1_path,
        stage3_path,
        seeds_path,
    )

    stage5_values = {
        "valuation_date": valuation_date,
        "portfolio_id": _string(portfolio, "portfolio_id", "portfolio"),
        "reporting_currency": _string(
            portfolio, "reporting_currency", "portfolio"
        ),
        "energy_unit": _string(units, "energy", "units"),
        "commodity_price_currency": _string(
            units, "commodity_price_currency", "units"
        ),
        "commodity_price_unit": _string(units, "commodity_price", "units"),
        "fx_quote_convention": _string(units, "fx_quote_convention", "units"),
    }
    stage3_values = {
        "valuation_date": stage3.valuation_date,
        "portfolio_id": stage3.portfolio_id,
        "reporting_currency": stage3.reporting_currency,
        "energy_unit": stage3.energy_unit,
        "commodity_price_currency": stage3.commodity_price_currency,
        "commodity_price_unit": stage3.commodity_price_unit,
        "fx_quote_convention": stage4_1.fx_quote_convention,
    }
    for field, stage3_value in stage3_values.items():
        if stage5_values[field] != stage3_value:
            raise ValueError(f"{field} must match Stage 3 configuration")

    stage4_1_foundation = {
        "valuation_date": stage4_1.valuation_date,
        "portfolio_id": stage4_1.portfolio_id,
        "reporting_currency": stage4_1.reporting_currency,
        "energy_unit": stage4_1.energy_unit,
        "commodity_price_currency": stage4_1.commodity_price_currency,
        "commodity_price_unit": stage4_1.commodity_price_unit,
        "fx_quote_convention": stage4_1.fx_quote_convention,
    }
    for field, stage4_value in stage4_1_foundation.items():
        if stage5_values[field] != stage4_value:
            raise ValueError(f"{field} must match Stage 4 configuration")

    if _string(
        exposure_policy,
        "net_quantity_sign",
        "exposure_policy",
    ) != "BUY_POSITIVE_SELL_NEGATIVE":
        raise ValueError("Unsupported Stage 5A net quantity sign convention")
    if _string(
        exposure_policy,
        "valuation_currency",
        "exposure_policy",
    ) != "EUR":
        raise ValueError("Stage 5A source valuation currency must be EUR")
    if _string(
        exposure_policy,
        "reporting_currency",
        "exposure_policy",
    ) != "CHF":
        raise ValueError("Stage 5A reporting currency must be CHF")

    aggregation_levels = _mapping(
        data,
        "aggregation_levels",
        EXPECTED_AGGREGATION_LEVELS,
    )
    coverage_statuses = _mapping(
        data,
        "coverage_statuses",
        EXPECTED_COVERAGE_STATUSES,
    )

    return Stage5AConfig(
        stage="5A",
        configuration_version="stage5a-1.0",
        valuation_date=valuation_date,
        portfolio_id=_string(portfolio, "portfolio_id", "portfolio"),
        reporting_currency=_string(
            portfolio, "reporting_currency", "portfolio"
        ),
        energy_unit=_string(units, "energy", "units"),
        commodity_price_currency=_string(
            units, "commodity_price_currency", "units"
        ),
        commodity_price_unit=_string(units, "commodity_price", "units"),
        fx_quote_convention=_string(units, "fx_quote_convention", "units"),
        net_quantity_sign="BUY_POSITIVE_SELL_NEGATIVE",
        valuation_currency="EUR",
        aggregation_levels=aggregation_levels,
        coverage_statuses=coverage_statuses,
    )
