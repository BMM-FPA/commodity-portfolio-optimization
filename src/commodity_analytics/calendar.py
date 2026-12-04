"""Deterministic calendar generation for Stage 2A."""

from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta
from typing import TypedDict

from commodity_analytics.config import Stage2AConfig


class CalendarRow(TypedDict):
    calendar_date: str
    year: int
    month: int
    day: int
    day_of_week: int
    is_weekday: int
    is_business_day: int
    calendar_version: str


class DeliveryMonthRow(TypedDict):
    delivery_month: str
    delivery_year: int
    delivery_month_number: int
    delivery_start_date: str
    delivery_end_date: str
    calendar_days: int


def generate_calendar(config: Stage2AConfig) -> list[CalendarRow]:
    """Generate one deterministic row for each configured calendar date."""
    rows: list[CalendarRow] = []
    current_date = config.start_date

    while current_date <= config.end_date:
        day_of_week = current_date.isoweekday()
        is_weekday = int(day_of_week <= 5)
        rows.append(
            {
                "calendar_date": current_date.isoformat(),
                "year": current_date.year,
                "month": current_date.month,
                "day": current_date.day,
                "day_of_week": day_of_week,
                "is_weekday": is_weekday,
                "is_business_day": is_weekday,
                "calendar_version": config.configuration_version,
            }
        )
        current_date += timedelta(days=1)

    if len(rows) != config.expected_calendar_dates:
        raise ValueError(
            "Generated calendar date count does not match Stage 2A configuration"
        )
    business_days = sum(row["is_business_day"] for row in rows)
    if business_days != config.expected_business_dates:
        raise ValueError(
            "Generated business day count does not match Stage 2A configuration"
        )
    return rows


def generate_delivery_months(config: Stage2AConfig) -> list[DeliveryMonthRow]:
    """Generate continuous monthly delivery periods from the configured horizon."""
    first_month = date(config.start_date.year, config.start_date.month, 1)
    if first_month.month == 12:
        first_month = date(first_month.year + 1, 1, 1)
    else:
        first_month = date(first_month.year, first_month.month + 1, 1)

    last_month_index = config.end_date.year * 12 + config.end_date.month - 1
    last_month_index += config.forward_maturity_count
    last_year, last_month_zero_indexed = divmod(last_month_index, 12)
    last_month = date(last_year, last_month_zero_indexed + 1, 1)

    rows: list[DeliveryMonthRow] = []
    current_month = first_month
    while current_month <= last_month:
        last_day = monthrange(current_month.year, current_month.month)[1]
        rows.append(
            {
                "delivery_month": current_month.isoformat(),
                "delivery_year": current_month.year,
                "delivery_month_number": current_month.month,
                "delivery_start_date": current_month.isoformat(),
                "delivery_end_date": date(
                    current_month.year, current_month.month, last_day
                ).isoformat(),
                "calendar_days": last_day,
            }
        )
        if current_month.month == 12:
            current_month = date(current_month.year + 1, 1, 1)
        else:
            current_month = date(current_month.year, current_month.month + 1, 1)

    if len(rows) != config.expected_delivery_months:
        raise ValueError(
            "Generated delivery month count does not match Stage 2A configuration"
        )
    return rows
