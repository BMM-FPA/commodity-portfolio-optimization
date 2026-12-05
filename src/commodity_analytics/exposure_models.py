"""Typed Stage 5A exposure-foundation structures."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, TypedDict


CoverageStatus = Literal["FULL", "PARTIAL", "FAILED"]
ExposureOutcomeStatus = Literal[
    "VALUED",
    "EXCLUDED",
    "UNSUPPORTED",
    "BLOCKED",
]
AggregationLevel = Literal[
    "PORTFOLIO",
    "BOOK",
    "COMMODITY",
    "MARKET",
    "DIRECTION",
    "CONTRACT_STATUS",
]


@dataclass(frozen=True)
class ContractExposure:
    run_id: str
    contract_id: str
    portfolio_id: str
    book_id: str
    commodity: str
    market_id: str
    contract_type: str
    contract_status: str
    delivery_status: str
    direction: str
    maturity_bucket: str
    valuation_inclusion_flag: int
    outcome_status: ExposureOutcomeStatus
    buy_quantity_mwh: float
    sell_quantity_mwh: float
    gross_positive_mwh: float
    gross_negative_mwh: float
    net_mwh: float
    absolute_gross_mwh: float
    gross_positive_value_eur: float | None
    gross_negative_value_eur: float | None
    net_value_eur: float | None
    net_value_chf: float | None
    blocking_reason: str | None


@dataclass(frozen=True)
class ExposureAggregation:
    run_id: str
    aggregation_level: AggregationLevel
    aggregation_key: str
    commodity: str | None
    contract_count: int
    valued_contract_count: int
    excluded_contract_count: int
    unsupported_contract_count: int
    blocked_contract_count: int
    buy_quantity_mwh: float
    sell_quantity_mwh: float
    gross_positive_mwh: float
    gross_negative_mwh: float
    net_mwh: float
    absolute_gross_mwh: float
    gross_positive_value_eur: float | None
    gross_negative_value_eur: float | None
    net_value_eur: float | None
    net_value_chf: float | None


@dataclass(frozen=True)
class ExposureRunSummary:
    run_id: str
    coverage_status: CoverageStatus
    selected_contract_count: int
    valued_contract_count: int
    excluded_contract_count: int
    unsupported_contract_count: int
    blocked_contract_count: int
    contract_exposure_count: int
    aggregation_count: int
    net_mwh: float
    net_value_eur: float | None
    net_value_chf: float | None
    blocking_control_count: int
    is_reconciled: bool


class ExposureControlRecord(TypedDict):
    run_id: str
    control_name: str
    dataset_name: str
    severity: Literal["INFO", "WARNING", "BLOCKING"]
    expected_value: str | None
    observed_value: str | None
    status: Literal["PASS", "FAIL", "WARN"]
    exception_message: str | None
    checked_at: str
