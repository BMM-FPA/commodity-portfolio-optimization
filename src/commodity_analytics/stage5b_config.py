"""Typed Stage 5B historical P&L replay configuration."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
import math
from pathlib import Path
from types import MappingProxyType
import tomllib

from commodity_analytics.config import load_stage2a_config
from commodity_analytics.stage5_config import load_stage5a_config


EXPECTED_MARKETS = ("APN", "APS", "HGG", "AGH")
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
class Stage5BConfig:
    stage: str
    configuration_version: str
    valuation_date: date
    portfolio_id: str
    reporting_currency: str
    energy_unit: str
    commodity_price_currency: str
    commodity_price_unit: str
    fx_quote_convention: str
    historical_start_date: date
    historical_end_date: date
    expected_business_dates: int
    expected_scenarios: int
    markets: tuple[str, ...]
    forward_ranks: int
    expected_forward_curve_records: int
    expected_fx_records: int
    expected_forward_curve_seed: int
    expected_fx_seed: int
    scenario_method: str
    curve_mapping: str
    fx_method: str
    valuation_method: str
    discounting: str
    rounding: str
    direction_sign: str
    reconciliation_tolerance: float
    coverage_statuses: Mapping[str, str]
    aggregation_levels: Mapping[str, str]


def _read_toml(path: str | Path, label: str) -> Mapping[str, object]:
    with Path(path).open("rb") as file:
        data = tomllib.load(file)
    if not isinstance(data, Mapping):
        raise ValueError(f"{label} must contain a TOML table")
    return data


def _table(data: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = data.get(key)
    if not isinstance(value, Mapping):
        raise ValueError(f"{key} must be a TOML table")
    return value


def _string(
    data: Mapping[str, object],
    key: str,
    section: str,
) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{section}.{key} must be a non-empty string")
    return value


def _integer(
    data: Mapping[str, object],
    key: str,
    section: str,
) -> int:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{section}.{key} must be an integer")
    return value


def _date(data: Mapping[str, object], key: str, section: str) -> date:
    value = _string(data, key, section)
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{section}.{key} must be an ISO-8601 date") from error


def _exact_mapping(
    data: Mapping[str, object],
    key: str,
    expected: Mapping[str, str],
) -> Mapping[str, str]:
    actual_table = _table(data, key)
    actual = {str(name): str(value) for name, value in actual_table.items()}
    if actual != dict(expected):
        raise ValueError(f"{key} differs from the approved Stage 5B policy")
    return MappingProxyType(actual)


def load_stage5b_config(
    stage5b_path: str | Path,
    stage5a_path: str | Path,
    stage4_2_path: str | Path,
    stage4_1_path: str | Path,
    stage3_path: str | Path,
    stage2a_path: str | Path,
    seeds_path: str | Path,
) -> Stage5BConfig:
    """Load Stage 5B policy and validate its upstream configurations."""
    data = _read_toml(stage5b_path, "Stage 5B configuration")
    if data.get("stage") != "5B":
        raise ValueError("Stage 5B configuration stage must be 5B")
    if data.get("configuration_version") != "stage5b-1.0":
        raise ValueError("Unsupported Stage 5B configuration version")

    stage5a = load_stage5a_config(
        stage5a_path,
        stage4_2_path,
        stage4_1_path,
        stage3_path,
        seeds_path,
    )
    stage2a = load_stage2a_config(stage2a_path, seeds_path)

    portfolio = _table(data, "portfolio")
    units = _table(data, "units")
    window = _table(data, "historical_window")
    scenario = _table(data, "scenario_policy")
    market_data = _table(data, "market_data")
    pnl_policy = _table(data, "pnl_policy")

    valuation_date = _date(data, "valuation_date", "root")
    historical_start_date = _date(window, "start_date", "historical_window")
    historical_end_date = _date(window, "end_date", "historical_window")
    if historical_end_date < historical_start_date:
        raise ValueError("historical_window.end_date must not precede start_date")

    expected_business_dates = _integer(
        window, "expected_business_dates", "historical_window"
    )
    expected_scenarios = _integer(window, "expected_scenarios", "historical_window")
    markets_value = market_data.get("markets")
    if (
        not isinstance(markets_value, list)
        or any(not isinstance(value, str) for value in markets_value)
    ):
        raise ValueError("market_data.markets must be an array of strings")
    markets = tuple(markets_value)
    forward_ranks = _integer(market_data, "forward_ranks", "market_data")
    expected_forward_curve_records = _integer(
        market_data, "expected_forward_curve_records", "market_data"
    )
    expected_fx_records = _integer(
        market_data, "expected_fx_records", "market_data"
    )

    config_values = {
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
    upstream_values = {
        "valuation_date": stage5a.valuation_date,
        "portfolio_id": stage5a.portfolio_id,
        "reporting_currency": stage5a.reporting_currency,
        "energy_unit": stage5a.energy_unit,
        "commodity_price_currency": stage5a.commodity_price_currency,
        "commodity_price_unit": stage5a.commodity_price_unit,
        "fx_quote_convention": stage5a.fx_quote_convention,
    }
    for field, upstream_value in upstream_values.items():
        if config_values[field] != upstream_value:
            raise ValueError(f"{field} must match Stage 5A configuration")

    expected_market_records = (
        stage2a.expected_business_dates
        * stage2a.expected_markets
        * stage2a.forward_maturity_count
    )
    if historical_start_date != stage2a.start_date:
        raise ValueError("historical start date must match Stage 2A")
    if historical_end_date != stage2a.end_date:
        raise ValueError("historical end date must match Stage 2A")
    if expected_business_dates != stage2a.expected_business_dates:
        raise ValueError("expected_business_dates must match Stage 2A")
    if expected_scenarios != expected_business_dates - 1:
        raise ValueError("expected_scenarios must equal business dates minus one")
    if markets != EXPECTED_MARKETS:
        raise ValueError("market_data.markets differs from the approved markets")
    if stage2a.expected_markets != len(markets):
        raise ValueError("market count must match Stage 2A")
    if forward_ranks != stage2a.forward_maturity_count:
        raise ValueError("forward_ranks must match Stage 2A maturities")
    if expected_forward_curve_records != expected_market_records:
        raise ValueError("expected_forward_curve_records must match Stage 2A")
    if expected_fx_records != stage2a.expected_fx_observations:
        raise ValueError("expected_fx_records must match Stage 2A")
    if valuation_date != stage5a.valuation_date:
        raise ValueError("valuation_date must match Stage 5A")

    if _string(scenario, "method", "scenario_policy") != (
        "HISTORICAL_TENOR_SIMPLE_RETURN"
    ):
        raise ValueError("Unsupported Stage 5B scenario method")
    if _string(scenario, "curve_mapping", "scenario_policy") != "CURVE_RANK":
        raise ValueError("Stage 5B curve mapping must use CURVE_RANK")
    if _string(scenario, "fx_method", "scenario_policy") != "PAIRED_SIMPLE_RETURN":
        raise ValueError("Stage 5B FX method must use paired simple returns")
    if _string(pnl_policy, "valuation_method", "pnl_policy") != (
        "UNDISCOUNTED_FORWARD_MARK"
    ):
        raise ValueError("Stage 5B valuation method must match Stage 4.2")
    if _string(pnl_policy, "discounting", "pnl_policy") != "NONE":
        raise ValueError("Stage 5B does not support discounting")
    if _string(pnl_policy, "rounding", "pnl_policy") != "PRESENTATION_ONLY":
        raise ValueError("Stage 5B rounding must be presentation-only")
    if _string(pnl_policy, "direction_sign", "pnl_policy") != (
        "BUY_POSITIVE_SELL_NEGATIVE"
    ):
        raise ValueError("Unsupported Stage 5B direction sign")

    tolerance_value = pnl_policy.get("reconciliation_tolerance")
    if (
        isinstance(tolerance_value, bool)
        or not isinstance(tolerance_value, (int, float))
        or not math.isfinite(tolerance_value)
        or tolerance_value <= 0
    ):
        raise ValueError("pnl_policy.reconciliation_tolerance must be positive")

    coverage_statuses = _exact_mapping(
        data, "coverage_statuses", EXPECTED_COVERAGE_STATUSES
    )
    aggregation_levels = _exact_mapping(
        data, "aggregation_levels", EXPECTED_AGGREGATION_LEVELS
    )

    return Stage5BConfig(
        stage="5B",
        configuration_version="stage5b-1.0",
        valuation_date=valuation_date,
        portfolio_id=config_values["portfolio_id"],
        reporting_currency=config_values["reporting_currency"],
        energy_unit=config_values["energy_unit"],
        commodity_price_currency=config_values["commodity_price_currency"],
        commodity_price_unit=config_values["commodity_price_unit"],
        fx_quote_convention=config_values["fx_quote_convention"],
        historical_start_date=historical_start_date,
        historical_end_date=historical_end_date,
        expected_business_dates=expected_business_dates,
        expected_scenarios=expected_scenarios,
        markets=markets,
        forward_ranks=forward_ranks,
        expected_forward_curve_records=expected_forward_curve_records,
        expected_fx_records=expected_fx_records,
        expected_forward_curve_seed=stage2a.forward_curve_seed,
        expected_fx_seed=stage2a.fx_seed,
        scenario_method="HISTORICAL_TENOR_SIMPLE_RETURN",
        curve_mapping="CURVE_RANK",
        fx_method="PAIRED_SIMPLE_RETURN",
        valuation_method="UNDISCOUNTED_FORWARD_MARK",
        discounting="NONE",
        rounding="PRESENTATION_ONLY",
        direction_sign="BUY_POSITIVE_SELL_NEGATIVE",
        reconciliation_tolerance=float(tolerance_value),
        coverage_statuses=coverage_statuses,
        aggregation_levels=aggregation_levels,
    )
