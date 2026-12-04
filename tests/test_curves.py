from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np

from commodity_analytics.calendar import (
    generate_calendar,
    generate_delivery_months,
)
from commodity_analytics.config import load_stage2a_config
from commodity_analytics.generate_curves import (
    CURVE_METHOD,
    GENERATOR_VERSION,
    MARKET_IDS,
    generate_curves,
)


ROOT = Path(__file__).resolve().parents[1]


def load_config():
    return load_stage2a_config(
        ROOT / "config" / "stage2a.toml",
        ROOT / "config" / "seeds.toml",
    )


def group_snapshots(rows):
    snapshots = defaultdict(list)
    for row in rows:
        snapshots[(row["valuation_date"], row["market_id"])].append(row)
    return snapshots


def test_generate_curves_has_expected_row_count_and_unique_keys():
    rows = generate_curves(load_config())
    keys = [
        (row["valuation_date"], row["market_id"], row["delivery_month"])
        for row in rows
    ]

    assert len(rows) == 75168
    assert len(set(keys)) == 75168


def test_every_business_day_and_market_has_a_complete_curve_snapshot():
    config = load_config()
    rows = generate_curves(config)
    business_dates = [
        row["calendar_date"]
        for row in generate_calendar(config)
        if row["is_business_day"] == 1
    ]
    snapshots = group_snapshots(rows)

    assert set(market_id for _, market_id in snapshots) == set(MARKET_IDS)
    assert set(snapshots) == {
        (valuation_date, market_id)
        for valuation_date in business_dates
        for market_id in MARKET_IDS
    }
    for snapshot in snapshots.values():
        assert len(snapshot) == 24
        assert sorted(row["curve_rank"] for row in snapshot) == list(range(1, 25))


def test_curve_maturities_are_consecutive_and_available():
    config = load_config()
    rows = generate_curves(config)
    available_months = {
        row["delivery_month"] for row in generate_delivery_months(config)
    }

    for (valuation_date, _), snapshot in group_snapshots(rows).items():
        valuation = date.fromisoformat(valuation_date)
        first_month_ordinal = valuation.year * 12 + valuation.month
        expected_months = []
        for offset in range(24):
            year, month_index = divmod(first_month_ordinal + offset, 12)
            expected_months.append(date(year, month_index + 1, 1).isoformat())

        maturities = [
            row["delivery_month"]
            for row in sorted(snapshot, key=lambda row: row["curve_rank"])
        ]
        assert maturities == expected_months
        assert set(maturities).issubset(available_months)


def test_forward_prices_are_positive_and_metadata_is_complete():
    config = load_config()
    rows = generate_curves(config)

    assert all(row["forward_price_eur_mwh"] > 0 for row in rows)
    assert all(row["curve_method"] == CURVE_METHOD for row in rows)
    assert all(row["generator_version"] == GENERATOR_VERSION for row in rows)
    assert all(row["seed_id"] == 260403 for row in rows)


def test_related_market_curves_are_correlated_but_not_identical():
    rows = generate_curves(load_config())
    prices = {
        market_id: np.array(
            [
                row["forward_price_eur_mwh"]
                for row in rows
                if row["market_id"] == market_id
            ]
        )
        for market_id in MARKET_IDS
    }

    assert np.corrcoef(prices["APN"], prices["APS"])[0, 1] > 0.5
    assert np.corrcoef(prices["HGG"], prices["AGH"])[0, 1] > 0.5
    assert len({tuple(prices[market_id]) for market_id in MARKET_IDS}) == 4


def test_generate_curves_is_reproducible():
    config = load_config()

    assert generate_curves(config) == generate_curves(config)
