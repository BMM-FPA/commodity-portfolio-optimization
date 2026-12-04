from datetime import date
from pathlib import Path

from commodity_analytics.calendar import generate_calendar
from commodity_analytics.config import load_stage2a_config
from commodity_analytics.generate_fx import (
    GENERATOR_VERSION,
    RATE_TYPE,
    generate_fx,
)


ROOT = Path(__file__).resolve().parents[1]


def load_config():
    return load_stage2a_config(
        ROOT / "config" / "stage2a.toml",
        ROOT / "config" / "seeds.toml",
    )


def test_generate_fx_covers_each_business_day():
    config = load_config()
    rows = generate_fx(config)
    expected_dates = [
        row["calendar_date"]
        for row in generate_calendar(config)
        if row["is_business_day"] == 1
    ]
    fx_dates = [row["fx_date"] for row in rows]

    assert len(rows) == 783
    assert len(set(fx_dates)) == 783
    assert fx_dates == expected_dates
    assert all(
        date.fromisoformat(fx_date).isoweekday() <= 5
        for fx_date in fx_dates
    )


def test_generate_fx_has_positive_rates_and_required_metadata():
    config = load_config()
    rows = generate_fx(config)

    assert all(row["rate_chf_per_eur"] > 0 for row in rows)
    assert all(row["currency_pair"] == "EUR/CHF" for row in rows)
    assert all(row["quote_convention"] == "CHF_PER_EUR" for row in rows)
    assert all(row["rate_type"] == RATE_TYPE for row in rows)
    assert all(row["generator_version"] == GENERATOR_VERSION for row in rows)
    assert all(row["seed_id"] == 260401 for row in rows)


def test_generate_fx_is_reproducible():
    config = load_config()

    assert generate_fx(config) == generate_fx(config)
