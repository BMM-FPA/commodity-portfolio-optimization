from pathlib import Path

from commodity_analytics.calendar import (
    generate_calendar,
    generate_delivery_months,
)
from commodity_analytics.config import load_stage2a_config


ROOT = Path(__file__).resolve().parents[1]


def load_config():
    return load_stage2a_config(
        ROOT / "config" / "stage2a.toml",
        ROOT / "config" / "seeds.toml",
    )


def test_generate_calendar_rows():
    config = load_config()
    rows = generate_calendar(config)

    assert len(rows) == 1_096
    assert len({row["calendar_date"] for row in rows}) == 1_096
    assert rows[0]["calendar_date"] == "2023-01-01"
    assert rows[-1]["calendar_date"] == "2025-12-31"
    assert sum(row["is_business_day"] for row in rows) == 783
    assert all(
        row["day_of_week"] == (index + 6) % 7 + 1
        for index, row in enumerate(rows)
    )
    assert all(
        row["is_weekday"] == int(row["day_of_week"] <= 5)
        and row["is_business_day"] == row["is_weekday"]
        for row in rows
    )
    assert all(row["calendar_version"] == config.configuration_version for row in rows)


def test_generate_continuous_delivery_months():
    rows = generate_delivery_months(load_config())

    assert len(rows) == 59
    assert rows[0]["delivery_month"] == "2023-02-01"
    assert rows[-1]["delivery_month"] == "2027-12-01"
    assert all(
        row["delivery_month"] == row["delivery_start_date"]
        for row in rows
    )
    assert all(
        row["calendar_days"]
        == int(row["delivery_end_date"][-2:])
        for row in rows
    )
    assert [
        (row["delivery_year"], row["delivery_month_number"]) for row in rows
    ] == [
        (2023 + (1 + index) // 12, (1 + index) % 12 + 1)
        for index in range(59)
    ]
    assert rows[11]["delivery_month"] == "2024-01-01"
    assert rows[12]["delivery_month"] == "2024-02-01"
    assert rows[12]["calendar_days"] == 29
