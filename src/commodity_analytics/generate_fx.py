"""Synthetic EUR/CHF FX rate generation for Stage 2A."""

from __future__ import annotations

from typing import TypedDict

import numpy as np
from numpy.random import Generator, PCG64

from commodity_analytics.calendar import generate_calendar
from commodity_analytics.config import Stage2AConfig


GENERATOR_VERSION = "stage2a-data-1.0"
RATE_TYPE = "SYNTHETIC_DAILY"
INITIAL_RATE_CHF_PER_EUR = 0.95
DAILY_LOG_RETURN_VOLATILITY = 0.003


class FXRow(TypedDict):
    fx_date: str
    currency_pair: str
    quote_convention: str
    rate_chf_per_eur: float
    rate_type: str
    generator_version: str
    seed_id: int


def generate_fx(config: Stage2AConfig) -> list[FXRow]:
    """Generate a reproducible synthetic EUR/CHF rate for each business day."""
    if not config.synthetic_market_calendar:
        raise ValueError("FX generation requires the synthetic market calendar")
    if config.fx_quote_convention != "CHF_PER_EUR":
        raise ValueError("FX generation requires the CHF_PER_EUR quote convention")

    business_dates = [
        row["calendar_date"]
        for row in generate_calendar(config)
        if row["is_business_day"] == 1
    ]
    if len(business_dates) != config.expected_fx_observations:
        raise ValueError(
            "Generated FX observation count does not match Stage 2A configuration"
        )

    rng: Generator = Generator(PCG64(config.fx_seed))
    daily_log_returns = rng.normal(
        loc=0.0,
        scale=DAILY_LOG_RETURN_VOLATILITY,
        size=len(business_dates) - 1,
    )
    cumulative_log_returns = np.concatenate(
        (np.array([0.0]), np.cumsum(daily_log_returns))
    )
    with np.errstate(over="raise", invalid="raise"):
        rates = INITIAL_RATE_CHF_PER_EUR * np.exp(cumulative_log_returns)

    if not np.all(np.isfinite(rates) & (rates > 0)):
        raise ValueError("Generated FX rates must be finite and strictly positive")

    return [
        {
            "fx_date": fx_date,
            "currency_pair": "EUR/CHF",
            "quote_convention": config.fx_quote_convention,
            "rate_chf_per_eur": float(rate),
            "rate_type": RATE_TYPE,
            "generator_version": GENERATOR_VERSION,
            "seed_id": config.fx_seed,
        }
        for fx_date, rate in zip(business_dates, rates, strict=True)
    ]
