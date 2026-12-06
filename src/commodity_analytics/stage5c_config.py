"""Stage 5C historical risk configuration loading and validation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
import math
from pathlib import Path
import tomllib

from commodity_analytics.stage5b_config import load_stage5b_config


EXPECTED_AGGREGATION_LEVELS = (
    "PORTFOLIO",
    "BOOK",
    "COMMODITY",
    "MARKET",
    "DIRECTION",
    "CONTRACT_STATUS",
)
EXPECTED_CONFIDENCE_LEVELS = (0.95, 0.99)
EXPECTED_CURRENCIES = ("EUR", "CHF")


@dataclass(frozen=True)
class Stage5CConfig:
    stage: str
    configuration_version: str
    coverage_policy_version: str
    valuation_date: date
    portfolio_id: str
    reporting_currency: str
    historical_start_date: date
    historical_end_date: date
    expected_scenarios: int
    expected_aggregation_groups: int
    confidence_levels: tuple[float, ...]
    currencies: tuple[str, ...]
    aggregation_levels: tuple[str, ...]
    var_method: str
    es_method: str
    loss_sign_convention: str
    reconciliation_tolerance: float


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


def _string(data: Mapping[str, object], key: str, section: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{section}.{key} must be a non-empty string")
    return value


def _integer(data: Mapping[str, object], key: str, section: str) -> int:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{section}.{key} must be a non-negative integer")
    return value


def _date(data: Mapping[str, object], key: str, section: str) -> date:
    value = _string(data, key, section)
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{section}.{key} must be an ISO-8601 date") from error


def _strings(
    data: Mapping[str, object],
    key: str,
    section: str,
) -> tuple[str, ...]:
    value = data.get(key)
    if (
        not isinstance(value, list)
        or any(not isinstance(item, str) or not item for item in value)
    ):
        raise ValueError(f"{section}.{key} must be an array of strings")
    return tuple(value)


def _confidences(data: Mapping[str, object]) -> tuple[float, ...]:
    value = data.get("confidence_levels")
    if (
        not isinstance(value, list)
        or any(
            isinstance(item, bool)
            or not isinstance(item, (int, float))
            or not math.isfinite(item)
            or not 0 < item < 1
            for item in value
        )
    ):
        raise ValueError("risk_policy.confidence_levels must be probabilities")
    return tuple(float(item) for item in value)


def load_stage5c_config(
    stage5c_path: str | Path,
    stage5b_path: str | Path,
    stage5a_path: str | Path,
    stage4_2_path: str | Path,
    stage4_1_path: str | Path,
    stage3_path: str | Path,
    stage2a_path: str | Path,
    seeds_path: str | Path,
) -> Stage5CConfig:
    """Load Stage 5C policy and validate it against Stage 5B."""
    data = _read_toml(stage5c_path, "Stage 5C configuration")
    if data.get("stage") != "5C":
        raise ValueError("Stage 5C configuration stage must be 5C")
    if data.get("configuration_version") != "stage5c-1.0":
        raise ValueError("Unsupported Stage 5C configuration version")
    coverage_policy_version = _string(
        _table(data, "coverage_policy"),
        "version",
        "coverage_policy",
    )
    if coverage_policy_version != "stage5c-coverage-1.0":
        raise ValueError("Unsupported Stage 5C coverage policy version")

    upstream = load_stage5b_config(
        stage5b_path,
        stage5a_path,
        stage4_2_path,
        stage4_1_path,
        stage3_path,
        stage2a_path,
        seeds_path,
    )
    portfolio = _table(data, "portfolio")
    window = _table(data, "historical_window")
    risk_policy = _table(data, "risk_policy")
    coverage_policy = _table(data, "coverage_policy")
    aggregation_policy = _table(data, "aggregation_policy")

    valuation_date = _date(data, "valuation_date", "root")
    portfolio_id = _string(portfolio, "portfolio_id", "portfolio")
    reporting_currency = _string(portfolio, "reporting_currency", "portfolio")
    start_date = _date(window, "start_date", "historical_window")
    end_date = _date(window, "end_date", "historical_window")
    expected_scenarios = _integer(
        window, "expected_scenarios", "historical_window"
    )
    expected_group_count = _integer(
        aggregation_policy,
        "expected_group_count",
        "aggregation_policy",
    )
    confidence_levels = _confidences(risk_policy)
    currencies = _strings(risk_policy, "currencies", "risk_policy")
    aggregation_levels = _strings(
        aggregation_policy,
        "levels",
        "aggregation_policy",
    )

    if end_date < start_date:
        raise ValueError("historical_window.end_date must not precede start_date")
    upstream_values = {
        "valuation_date": (valuation_date, upstream.valuation_date),
        "portfolio_id": (portfolio_id, upstream.portfolio_id),
        "reporting_currency": (reporting_currency, upstream.reporting_currency),
        "historical_start_date": (start_date, upstream.historical_start_date),
        "historical_end_date": (end_date, upstream.historical_end_date),
        "expected_scenarios": (expected_scenarios, upstream.expected_scenarios),
    }
    for field, (actual, expected) in upstream_values.items():
        if actual != expected:
            raise ValueError(f"{field} must match Stage 5B configuration")

    if confidence_levels != EXPECTED_CONFIDENCE_LEVELS:
        raise ValueError("confidence levels must be exactly 95% and 99%")
    if currencies != EXPECTED_CURRENCIES:
        raise ValueError("risk currencies must be EUR and CHF")
    if aggregation_levels != EXPECTED_AGGREGATION_LEVELS:
        raise ValueError("aggregation levels differ from Stage 5B")
    if expected_group_count <= 0:
        raise ValueError("expected aggregation group count must be positive")

    var_method = _string(risk_policy, "var_method", "risk_policy")
    if var_method != "EMPIRICAL_NEAREST_RANK":
        raise ValueError("Unsupported Stage 5C VaR method")
    es_method = _string(risk_policy, "es_method", "risk_policy")
    if es_method != "EXACT_FRACTIONAL_TAIL_MEAN":
        raise ValueError("Unsupported Stage 5C Expected Shortfall method")
    sign_convention = _string(
        risk_policy,
        "loss_sign_convention",
        "risk_policy",
    )
    if sign_convention != "LOSS_POSITIVE":
        raise ValueError("Stage 5C loss sign convention must be LOSS_POSITIVE")

    tolerance = risk_policy.get("reconciliation_tolerance")
    if (
        isinstance(tolerance, bool)
        or not isinstance(tolerance, (int, float))
        or not math.isfinite(tolerance)
        or tolerance <= 0
        or tolerance != upstream.reconciliation_tolerance
    ):
        raise ValueError(
            "risk_policy.reconciliation_tolerance must be positive and match Stage 5B"
        )

    return Stage5CConfig(
        stage="5C",
        configuration_version="stage5c-1.0",
        coverage_policy_version=coverage_policy_version,
        valuation_date=valuation_date,
        portfolio_id=portfolio_id,
        reporting_currency=reporting_currency,
        historical_start_date=start_date,
        historical_end_date=end_date,
        expected_scenarios=expected_scenarios,
        expected_aggregation_groups=expected_group_count,
        confidence_levels=confidence_levels,
        currencies=currencies,
        aggregation_levels=aggregation_levels,
        var_method=var_method,
        es_method=es_method,
        loss_sign_convention=sign_convention,
        reconciliation_tolerance=float(tolerance),
    )
