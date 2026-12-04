"""Synthetic spot and settlement price generation for Stage 2A."""

from __future__ import annotations

from datetime import date
from typing import TypedDict

import numpy as np
from numpy.random import Generator, PCG64

from commodity_analytics.calendar import generate_calendar
from commodity_analytics.config import Stage2AConfig


GENERATOR_VERSION = "stage2a-data-1.0"
PRICE_STATUS = "SYNTHETIC_DAILY"
MARKET_IDS = ("APN", "APS", "HGG", "AGH")


class SpotRow(TypedDict):
    price_date: str
    market_id: str
    spot_price_eur_mwh: float
    settlement_price_eur_mwh: float
    price_status: str
    generator_version: str
    seed_id: int


def generate_spot(config: Stage2AConfig) -> list[SpotRow]:
    """Generate reproducible synthetic spot and settlement prices."""
    if not config.synthetic_market_calendar:
        raise ValueError("Spot generation requires the synthetic market calendar")
    if config.commodity_price_currency != "EUR":
        raise ValueError("Spot prices must be generated in EUR")
    if config.commodity_price_unit != "EUR/MWh":
        raise ValueError("Spot prices must use EUR/MWh")
    if config.spot_seed != 260402:
        raise ValueError("Spot seed must be 260402")
    if config.expected_markets != len(MARKET_IDS):
        raise ValueError("Spot generation requires exactly four markets")

    business_dates = [
        row["calendar_date"]
        for row in generate_calendar(config)
        if row["is_business_day"] == 1
    ]
    if len(business_dates) != config.expected_business_dates:
        raise ValueError(
            "Generated spot business-day count does not match Stage 2A configuration"
        )
    if len(business_dates) * len(MARKET_IDS) != (
        config.expected_spot_settlement_records
    ):
        raise ValueError(
            "Generated spot record count does not match Stage 2A configuration"
        )

    rng: Generator = Generator(PCG64(config.spot_seed))
    day_count = len(business_dates)
    market_count = len(MARKET_IDS)

    day_numbers = np.array(
        [date.fromisoformat(value).timetuple().tm_yday for value in business_dates],
        dtype=float,
    )
    seasonal_cycle = (
        np.sin(2.0 * np.pi * day_numbers / 365.25)
        + 0.35 * np.sin(4.0 * np.pi * day_numbers / 365.25)
    )

    common_daily = rng.normal(0.0, 0.0045, size=day_count)
    common_return = np.cumsum(common_daily)
    market_daily = rng.normal(0.0, 0.003, size=(day_count, market_count))
    market_specific_return = np.cumsum(market_daily, axis=0)

    baseline = np.array([72.0, 58.0, 42.0, 36.0])
    seasonal_amplitude = np.array([0.10, 0.08, 0.16, 0.13])
    seasonal_sign = np.array([1.0, 1.0, -1.0, -1.0])

    spot_log_prices = (
        np.log(baseline)[None, :]
        + (0.62 * common_return[:, None])
        + (0.38 * market_specific_return)
        + (
            seasonal_amplitude[None, :]
            * seasonal_sign[None, :]
            * seasonal_cycle[:, None]
        )
    )

    settlement_common = np.cumsum(rng.normal(0.0, 0.0035, size=day_count))
    settlement_market = np.cumsum(
        rng.normal(0.0, 0.0025, size=(day_count, market_count)),
        axis=0,
    )
    settlement_log_prices = (
        np.log(baseline)[None, :]
        + (0.55 * settlement_common[:, None])
        + (0.45 * settlement_market)
        + (
            seasonal_amplitude[None, :]
            * seasonal_sign[None, :]
            * seasonal_cycle[:, None]
        )
    )

    with np.errstate(over="raise", invalid="raise"):
        spot_prices = np.exp(spot_log_prices)
        settlement_prices = np.exp(settlement_log_prices)

    if not np.all(np.isfinite(spot_prices) & (spot_prices > 0)):
        raise ValueError("Generated spot prices must be finite and strictly positive")
    if not np.all(
        np.isfinite(settlement_prices) & (settlement_prices > 0)
    ):
        raise ValueError(
            "Generated settlement prices must be finite and strictly positive"
        )

    rows: list[SpotRow] = []
    for day_index, price_date in enumerate(business_dates):
        for market_index, market_id in enumerate(MARKET_IDS):
            rows.append(
                {
                    "price_date": price_date,
                    "market_id": market_id,
                    "spot_price_eur_mwh": float(
                        spot_prices[day_index, market_index]
                    ),
                    "settlement_price_eur_mwh": float(
                        settlement_prices[day_index, market_index]
                    ),
                    "price_status": PRICE_STATUS,
                    "generator_version": GENERATOR_VERSION,
                    "seed_id": config.spot_seed,
                }
            )

    return rows
