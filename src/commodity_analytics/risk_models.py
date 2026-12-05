"""Typed Stage 5C historical VaR and Expected Shortfall records."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, TypedDict


CoverageStatus = Literal["FULL", "PARTIAL", "FAILED"]
Currency = Literal["EUR", "CHF"]
AggregationLevel = Literal[
    "PORTFOLIO",
    "BOOK",
    "COMMODITY",
    "MARKET",
    "DIRECTION",
    "CONTRACT_STATUS",
]
ControlStatus = Literal["PASS", "FAIL"]


@dataclass(frozen=True)
class HistoricalRiskResult:
    run_id: str
    aggregation_level: AggregationLevel
    aggregation_key: str
    currency: Currency
    confidence_level: float
    observation_count: int
    tail_observation_mass: float
    value_at_risk_loss: float
    expected_shortfall_loss: float
    var_boundary_pnl: float
    es_tail_mean_pnl: float


@dataclass(frozen=True)
class HistoricalRiskRunSummary:
    run_id: str
    coverage_status: CoverageStatus
    scenario_count: int
    aggregation_group_count: int
    result_count: int
    input_count: int
    control_count: int
    blocking_control_count: int
    is_reconciled: bool


class HistoricalRiskControlRecord(TypedDict):
    run_id: str
    control_name: str
    dataset_name: str
    severity: Literal["BLOCKING"]
    expected_value: str
    observed_value: str
    status: ControlStatus
    exception_message: str | None
    checked_at: str


class HistoricalRiskInputRecord(TypedDict):
    run_id: str
    dataset_name: Literal["STAGE5B_RUN_SUMMARY", "STAGE5B_SCENARIO_AGGREGATIONS"]
    start_date: str
    end_date: str
    source_version: str
    record_count: int
    content_fingerprint: str
