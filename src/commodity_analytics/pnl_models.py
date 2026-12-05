"""Typed Stage 5B historical P&L replay structures."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, TypedDict


CoverageStatus = Literal["FULL", "PARTIAL", "FAILED"]
OutcomeStatus = Literal["VALUED", "EXCLUDED", "UNSUPPORTED", "BLOCKED"]
AggregationLevel = Literal[
    "PORTFOLIO",
    "BOOK",
    "COMMODITY",
    "MARKET",
    "DIRECTION",
    "CONTRACT_STATUS",
]
ControlStatus = Literal["PASS", "FAIL", "WARN"]


@dataclass(frozen=True)
class HistoricalScenario:
    scenario_index: int
    previous_date: str
    scenario_date: str
    fx_return: float
    factor_returns: dict[str, float]


@dataclass(frozen=True)
class ContractPnlResult:
    run_id: str
    scenario_index: int
    contract_id: str
    outcome_status: OutcomeStatus
    pnl_eur: float | None
    pnl_chf: float | None
    reason: str | None


@dataclass(frozen=True)
class PnlAggregation:
    run_id: str
    scenario_index: int
    aggregation_level: AggregationLevel
    aggregation_key: str
    commodity: str | None
    contract_count: int
    valued_contract_count: int
    excluded_contract_count: int
    unsupported_contract_count: int
    blocked_contract_count: int
    pnl_eur: float
    pnl_chf: float


@dataclass(frozen=True)
class PnlRunSummary:
    run_id: str
    coverage_status: CoverageStatus
    selected_contract_count: int
    valued_contract_count: int
    excluded_contract_count: int
    unsupported_contract_count: int
    blocked_contract_count: int
    scenario_count: int
    contract_result_count: int
    aggregation_count: int
    blocking_control_count: int
    is_reconciled: bool


class PnlControlRecord(TypedDict):
    run_id: str
    control_name: str
    dataset_name: str
    severity: Literal["BLOCKING"]
    expected_value: str
    observed_value: str
    status: ControlStatus
    exception_message: str | None
    checked_at: str


class PnlInputProvenance(TypedDict):
    run_id: str
    dataset_name: str
    start_date: str
    end_date: str
    source_version: str
    seed_id: int | None
    record_count: int
    content_fingerprint: str


@dataclass(frozen=True)
class PnlReplaySummary:
    run_id: str
    coverage_status: CoverageStatus
    selected_contract_count: int
    valued_contract_count: int
    excluded_contract_count: int
    unsupported_contract_count: int
    blocked_contract_count: int
    scenario_count: int
