"""Typed configuration loading for Stage 2A."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
import tomllib


@dataclass(frozen=True)
class Stage2AConfig:
    stage: str
    configuration_version: str
    start_date: date
    end_date: date
    forward_maturity_count: int
    reporting_currency: str
    energy_unit: str
    commodity_price_currency: str
    commodity_price_unit: str
    fx_quote_convention: str
    synthetic_market_calendar: bool
    expected_markets: int
    expected_calendar_dates: int
    expected_business_dates: int
    expected_delivery_months: int
    expected_fx_observations: int
    expected_spot_settlement_records: int
    expected_forward_curve_records: int
    fx_seed: int
    spot_seed: int
    forward_curve_seed: int


def load_stage2a_config(
    stage2a_path: str | Path,
    seeds_path: str | Path,
) -> Stage2AConfig:
    """Load and validate Stage 2A TOML configuration files."""
    with Path(stage2a_path).open("rb") as file:
        stage = tomllib.load(file)
    with Path(seeds_path).open("rb") as file:
        seeds = tomllib.load(file)

    market = stage["market_data"]
    expected = stage["expected_counts"]

    start = date.fromisoformat(market["start_date"])
    end = date.fromisoformat(market["end_date"])
    if end < start:
        raise ValueError("end_date must not precede start_date")

    maturity_count = int(market["forward_maturity_count"])
    if maturity_count != 24:
        raise ValueError("Stage 2A requires exactly 24 forward maturities")

    if market["reporting_currency"] != "CHF":
        raise ValueError("Stage 2A reporting currency must be CHF")
    if market["energy_unit"] != "MWh":
        raise ValueError("Stage 2A energy unit must be MWh")
    if market["commodity_price_currency"] != "EUR":
        raise ValueError("Stage 2A commodity prices must be generated in EUR")
    if market["commodity_price_unit"] != "EUR/MWh":
        raise ValueError("Stage 2A commodity price unit must be EUR/MWh")
    if market["fx_quote_convention"] != "CHF_PER_EUR":
        raise ValueError("Stage 2A FX convention must be CHF_PER_EUR")

    fx_seed = int(seeds["seeds"]["fx_seed"])
    spot_seed = int(seeds["seeds"]["spot_seed"])
    curve_seed = int(seeds["seeds"]["forward_curve_seed"])

    if fx_seed != 260401:
        raise ValueError("FX seed must be 260401")
    if spot_seed != 260402:
        raise ValueError("Spot seed must be 260402")
    if curve_seed != 260403:
        raise ValueError("Forward curve seed must be 260403")

    return Stage2AConfig(
        stage=str(stage["stage"]),
        configuration_version=str(stage["configuration_version"]),
        start_date=start,
        end_date=end,
        forward_maturity_count=maturity_count,
        reporting_currency=str(market["reporting_currency"]),
        energy_unit=str(market["energy_unit"]),
        commodity_price_currency=str(market["commodity_price_currency"]),
        commodity_price_unit=str(market["commodity_price_unit"]),
        fx_quote_convention=str(market["fx_quote_convention"]),
        synthetic_market_calendar=bool(market["synthetic_market_calendar"]),
        expected_markets=int(expected["markets"]),
        expected_calendar_dates=int(expected["calendar_dates"]),
        expected_business_dates=int(expected["business_dates"]),
        expected_delivery_months=int(expected["delivery_months"]),
        expected_fx_observations=int(expected["fx_observations"]),
        expected_spot_settlement_records=int(expected["spot_settlement_records"]),
        expected_forward_curve_records=int(expected["forward_curve_records"]),
        fx_seed=fx_seed,
        spot_seed=spot_seed,
        forward_curve_seed=curve_seed,
    )
