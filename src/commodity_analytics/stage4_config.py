"""Typed Stage 4.1 configuration loading and Stage 3 consistency checks."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import tomllib

from commodity_analytics.stage3_config import load_stage3_config


@dataclass(frozen=True)
class Stage4Config:
    stage: str
    configuration_version: str
    valuation_date: date
    portfolio_id: str
    reporting_currency: str
    energy_unit: str
    commodity_price_currency: str
    commodity_price_unit: str
    fx_quote_convention: str


def _table(data: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = data.get(key)
    if not isinstance(value, Mapping):
        raise ValueError(f"{key} must be a TOML table")
    return value


def _required_string(data: Mapping[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string")
    return value


def _read_stage4(stage4_path: str | Path) -> Mapping[str, object]:
    with Path(stage4_path).open("rb") as file:
        return tomllib.load(file)


def _read_stage3_fx_convention(stage3_path: str | Path) -> str:
    with Path(stage3_path).open("rb") as file:
        stage3 = tomllib.load(file)
    units = _table(stage3, "units")
    return _required_string(units, "fx_quote_convention")


def load_stage4_config(
    stage4_path: str | Path,
    stage3_path: str | Path,
    seeds_path: str | Path,
) -> Stage4Config:
    """Load Stage 4.1 settings and require consistency with validated Stage 3."""
    stage4 = _read_stage4(stage4_path)
    stage3 = load_stage3_config(stage3_path, seeds_path)
    stage3_fx_convention = _read_stage3_fx_convention(stage3_path)

    if stage4.get("stage") != "4.1":
        raise ValueError("Stage 4 configuration stage must be 4.1")
    if stage4.get("configuration_version") != "stage4-1.0":
        raise ValueError("Unsupported Stage 4 configuration version")

    try:
        valuation_date = date.fromisoformat(
            _required_string(stage4, "valuation_date")
        )
    except ValueError as error:
        raise ValueError("valuation_date must be an ISO-8601 date") from error

    portfolio = _table(stage4, "portfolio")
    units = _table(stage4, "units")
    config = Stage4Config(
        stage="4.1",
        configuration_version="stage4-1.0",
        valuation_date=valuation_date,
        portfolio_id=_required_string(portfolio, "portfolio_id"),
        reporting_currency=_required_string(portfolio, "reporting_currency"),
        energy_unit=_required_string(units, "energy"),
        commodity_price_currency=_required_string(
            units, "commodity_price_currency"
        ),
        commodity_price_unit=_required_string(units, "commodity_price"),
        fx_quote_convention=_required_string(units, "fx_quote_convention"),
    )

    stage3_values = {
        "valuation_date": stage3.valuation_date,
        "portfolio_id": stage3.portfolio_id,
        "reporting_currency": stage3.reporting_currency,
        "energy_unit": stage3.energy_unit,
        "commodity_price_currency": stage3.commodity_price_currency,
        "commodity_price_unit": stage3.commodity_price_unit,
        "fx_quote_convention": stage3_fx_convention,
    }
    for field, stage3_value in stage3_values.items():
        if getattr(config, field) != stage3_value:
            raise ValueError(f"{field} must match Stage 3 configuration")

    return config
