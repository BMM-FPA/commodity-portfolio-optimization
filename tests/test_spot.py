from datetime import date
from pathlib import Path

from commodity_analytics.calendar import generate_calendar
from commodity_analytics.config import load_stage2a_config
from commodity_analytics.generate_spot import (
    GENERATOR_VERSION,
    MARKET_IDS,
    PRICE_STATUS,
    generate_spot,
)


ROOT = Path(__file__).resolve().parents[1]


def load_config():
    return load_stage2a_config(
        ROOT / "config" / "stage2a.toml",
        ROOT / "config" / "seeds.toml",
    )


def test_generate_spot_has_exact_row_count_and_unique_composite_keys():
    config = load_config()
    rows = generate_spot(config)
    keys = [(row["price_date"], row["market_id"]) for row in rows]

    assert len(rows) == 3132
    assert len(set(keys)) == 3132


def test_generate_spot_covers_business_dates_and_all_markets():
    config = load_config()
    rows = generate_spot(config)
    business_dates = [
        row["calendar_date"]
        for row in generate_calendar(config)
        if row["is_business_day"] == 1
    ]
    keys = {(row["price_date"], row["market_id"]) for row in rows}

    assert len({row["price_date"] for row in rows}) == 783
    assert set(row["market_id"] for row in rows) == set(MARKET_IDS)
    assert {(price_date, market_id) for price_date in business_dates for market_id in MARKET_IDS} == keys
    assert all(
        date.fromisoformat(row["price_date"]).isoweekday() <= 5
        for row in rows
    )


def test_generate_spot_prices_are_positive_and_metadata_is_complete():
    config = load_config()
    rows = generate_spot(config)

    assert all(row["spot_price_eur_mwh"] > 0 for row in rows)
    assert all(row["settlement_price_eur_mwh"] > 0 for row in rows)
    assert all(row["price_status"] == PRICE_STATUS for row in rows)
    assert all(row["generator_version"] == GENERATOR_VERSION for row in rows)
    assert all(row["seed_id"] == 260402 for row in rows)


def test_generate_spot_series_are_distinct_and_reproducible():
    config = load_config()
    rows = generate_spot(config)

    for market_id in MARKET_IDS:
        spot_series = [
            row["spot_price_eur_mwh"]
            for row in rows
            if row["market_id"] == market_id
        ]
        settlement_series = [
            row["settlement_price_eur_mwh"]
            for row in rows
            if row["market_id"] == market_id
        ]
        assert spot_series != settlement_series

    assert len({
        tuple(
            row["spot_price_eur_mwh"]
            for row in rows
            if row["market_id"] == market_id
        )
        for market_id in MARKET_IDS
    }) == len(MARKET_IDS)

    assert generate_spot(config) == rows
