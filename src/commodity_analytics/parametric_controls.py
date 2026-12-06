"""Stage 5D control names and deterministic source fingerprints."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from typing import Iterator


CONTROL_NAMES = (
    "source_run_eligibility",
    "source_coverage_reconciliation",
    "input_provenance_integrity",
    "scenario_factor_panel",
    "base_market_mapping",
    "valuation_exposure_reconciliation",
    "sensitivity_reconciliation",
    "sample_covariance_integrity",
    "linearized_replay_reconciliation",
    "interaction_reconciliation",
    "var_es_formula_reconciliation",
    "output_coverage_reconciliation",
)

RUN_DATASETS = (
    "run_manifest",
    "valuation_runs",
    "valuation_run_summary",
    "valuation_run_inputs",
    "validation_results",
    "valuation_contract_results",
    "valuation_delivery_results",
    "exposure_run_summary",
    "contract_exposures",
    "exposure_aggregations",
    "exposure_control_results",
    "pnl_run_summary",
    "pnl_run_inputs",
    "pnl_scenarios",
    "contract_pnl_results",
    "pnl_aggregations",
    "pnl_control_results",
    "historical_risk_run_summary",
    "historical_risk_inputs",
    "historical_risk_group_coverage",
    "historical_risk_control_results",
)
MARKET_DATASETS = ("calendar", "forward_curves", "fx_rates", "markets")
DATASETS = (*RUN_DATASETS, "contracts", *MARKET_DATASETS)


class ControlFailure(ValueError):
    """A specific blocking Stage 5D control has failed."""

    def __init__(self, control: str, message: str):
        super().__init__(message)
        self.control = control


def require(condition: bool, control: str, message: str) -> None:
    if not condition:
        raise ControlFailure(control, message)


def source_rows(
    connection: sqlite3.Connection,
    dataset: str,
    run_id: str,
    start_date: str,
    end_date: str,
    portfolio_id: str,
) -> Iterator[tuple[object, ...]]:
    if dataset in RUN_DATASETS:
        columns = connection.execute(f"PRAGMA table_info({dataset})").fetchall()
        primary_key = [row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]]
        if not primary_key:
            raise ValueError(f"Dataset {dataset} has no primary key")
        query = f"SELECT * FROM {dataset} WHERE run_id = ? ORDER BY {', '.join(primary_key)}"
        parameters = (run_id,)
    elif dataset == "contracts":
        query = "SELECT * FROM contracts WHERE portfolio_id = ? ORDER BY contract_id"
        parameters = (portfolio_id,)
    elif dataset == "calendar":
        query = "SELECT * FROM calendar WHERE calendar_date BETWEEN ? AND ? ORDER BY calendar_date"
        parameters = (start_date, end_date)
    elif dataset == "forward_curves":
        query = "SELECT * FROM forward_curves WHERE valuation_date BETWEEN ? AND ? ORDER BY valuation_date, market_id, delivery_month"
        parameters = (start_date, end_date)
    elif dataset == "fx_rates":
        query = "SELECT * FROM fx_rates WHERE fx_date BETWEEN ? AND ? ORDER BY fx_date"
        parameters = (start_date, end_date)
    elif dataset == "markets":
        query = "SELECT * FROM markets ORDER BY market_id"
        parameters = ()
    else:
        raise ValueError(f"Unknown Stage 5D source dataset {dataset!r}")
    yield from connection.execute(query, parameters)


def fingerprint(rows: Iterator[tuple[object, ...]]) -> tuple[int, str]:
    digest = hashlib.sha256()
    count = 0
    for row in rows:
        safe = [repr(v) if isinstance(v, float) and not math.isfinite(v) else v for v in row]
        digest.update(json.dumps(safe, separators=(",", ":"), ensure_ascii=True).encode())
        digest.update(b"\n")
        count += 1
    return count, digest.hexdigest()
