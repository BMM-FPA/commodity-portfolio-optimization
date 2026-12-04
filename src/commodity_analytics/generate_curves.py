"""Synthetic 24-month forward-curve generation for Stage 2A."""

from __future__ import annotations

from datetime import date
from typing import TypedDict

import numpy as np
from numpy.random import Generator, PCG64

from commodity_analytics.calendar import generate_calendar, generate_delivery_months
from commodity_analytics.config import Stage2AConfig


GENERATOR_VERSION = "stage2a-data-1.0"
CURVE_METHOD = "SYNTHETIC_SEASONAL_BASIS"
MARKET_IDS = ("APN", "APS", "HGG", "AGH")


class ForwardCurveRow(TypedDict):
    valuation_date: str
    market_id: str
    delivery_month: str
    forward_price_eur_mwh: float
    curve_rank: int
    curve_method: str
    generator_version: str
    seed_id: int


def _month_ordinal(year: int, month: int) -> int:
    return year * 12 + month - 1


def _month_from_ordinal(ordinal: int) -> date:
    year, month_index = divmod(ordinal, 12)
    return date(year, month_index + 1, 1)


def _cumulative_factor(rng: Generator, day_count: int, volatility: float) -> np.ndarray:
    if day_count <= 1:
        return np.zeros(day_count, dtype=float)
    increments = rng.normal(0.0, volatility, size=day_count - 1)
    return np.concatenate((np.array([0.0]), np.cumsum(increments)))


def generate_curves(config: Stage2AConfig) -> list[ForwardCurveRow]:
    """Generate reproducible synthetic forward curves for each business day."""
    if not config.synthetic_market_calendar:
        raise ValueError("Forward-curve generation requires the synthetic market calendar")
    if config.commodity_price_currency != "EUR":
        raise ValueError("Forward-curve prices must be generated in EUR")
    if config.commodity_price_unit != "EUR/MWh":
        raise ValueError("Forward-curve prices must use EUR/MWh")
    if config.forward_curve_seed != 260403:
        raise ValueError("Forward-curve seed must be 260403")
    if config.expected_markets != len(MARKET_IDS):
        raise ValueError("Forward-curve generation requires exactly four markets")
    if config.forward_maturity_count != 24:
        raise ValueError("Forward-curve generation requires exactly 24 maturities")

    business_dates = [
        row["calendar_date"]
        for row in generate_calendar(config)
        if row["is_business_day"] == 1
    ]
    if len(business_dates) != config.expected_business_dates:
        raise ValueError(
            "Generated business-day count does not match Stage 2A configuration"
        )

    delivery_months = [
        row["delivery_month"] for row in generate_delivery_months(config)
    ]
    available_months = set(delivery_months)
    if len(delivery_months) != config.expected_delivery_months:
        raise ValueError(
            "Generated delivery-month count does not match Stage 2A configuration"
        )

    maturity_count = config.forward_maturity_count
    expected_rows = len(business_dates) * len(MARKET_IDS) * maturity_count
    if expected_rows != config.expected_forward_curve_records:
        raise ValueError(
            "Generated forward-curve row count does not match Stage 2A configuration"
        )

    curve_months: list[list[str]] = []
    for valuation_date in business_dates:
        valuation = date.fromisoformat(valuation_date)
        first_ordinal = _month_ordinal(valuation.year, valuation.month) + 1
        maturities = [
            _month_from_ordinal(first_ordinal + offset).isoformat()
            for offset in range(maturity_count)
        ]
        if not set(maturities).issubset(available_months):
            raise ValueError(
                f"Forward maturities for {valuation_date} are not in the "
                "configured delivery-month dimension"
            )
        curve_months.append(maturities)

    rng: Generator = Generator(PCG64(config.forward_curve_seed))
    day_count = len(business_dates)
    market_count = len(MARKET_IDS)
    maturity_years = np.arange(1, maturity_count + 1, dtype=float) / 12.0
    delivery_month_numbers = np.array(
        [
            date.fromisoformat(maturity).month
            for maturities in curve_months
            for maturity in maturities
        ],
        dtype=int,
    ).reshape(day_count, maturity_count)

    seasonal_cycle = (
        np.cos(2.0 * np.pi * (delivery_month_numbers - 1) / 12.0)
        + 0.25
        * np.cos(4.0 * np.pi * (delivery_month_numbers - 1) / 12.0)
    )

    global_factor = _cumulative_factor(rng, day_count, 0.0025)
    group_factors = np.column_stack(
        (
            _cumulative_factor(rng, day_count, 0.0020),
            _cumulative_factor(rng, day_count, 0.0020),
        )
    )
    market_factors = np.column_stack(
        [
            _cumulative_factor(rng, day_count, 0.0013)
            for _ in range(market_count)
        ]
    )
    maturity_noise = rng.normal(
        0.0,
        0.001,
        size=(day_count, maturity_count, market_count),
    )

    base_prices = np.array([76.0, 68.0, 38.0, 33.0])
    hub_basis = np.array([1.07, 0.96, 1.04, 0.93])
    seasonal_amplitudes = np.array([0.15, 0.12, 0.11, 0.09])
    maturity_slopes = np.array([0.012, -0.006, 0.004, -0.008])
    maturity_curvatures = np.array([0.002, 0.001, -0.001, 0.0015])
    market_groups = np.array([0, 0, 1, 1])

    maturity_structure = (
        maturity_years[:, None] * maturity_slopes[None, :]
        + maturity_years[:, None] ** 2 * maturity_curvatures[None, :]
    )
    log_prices = (
        np.log(base_prices * hub_basis)[None, None, :]
        + 0.55 * global_factor[:, None, None]
        + 0.30 * group_factors[:, market_groups][:, None, :]
        + 0.15 * market_factors[:, None, :]
        + seasonal_cycle[:, :, None]
        * seasonal_amplitudes[None, None, :]
        + maturity_structure[None, :, :]
        + maturity_noise
    )

    with np.errstate(over="raise", invalid="raise"):
        prices = np.exp(log_prices)
    if not np.all(np.isfinite(prices) & (prices > 0)):
        raise ValueError("Generated forward prices must be finite and strictly positive")

    rows: list[ForwardCurveRow] = []
    for day_index, valuation_date in enumerate(business_dates):
        for market_index, market_id in enumerate(MARKET_IDS):
            for maturity_index, delivery_month in enumerate(
                curve_months[day_index]
            ):
                rows.append(
                    {
                        "valuation_date": valuation_date,
                        "market_id": market_id,
                        "delivery_month": delivery_month,
                        "forward_price_eur_mwh": float(
                            prices[day_index, maturity_index, market_index]
                        ),
                        "curve_rank": maturity_index + 1,
                        "curve_method": CURVE_METHOD,
                        "generator_version": GENERATOR_VERSION,
                        "seed_id": config.forward_curve_seed,
                    }
                )

    return rows
