"""Coverage-aware analytical optimisation of governed synthetic direct hedges."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import math
from pathlib import Path
import platform
import sqlite3
import sys
from typing import Any

import highspy
import numpy as np

from commodity_analytics.hedge_optimisation_controls import ARTIFACTS, CONTROL_NAMES, INPUT_DATASETS
from commodity_analytics.hedge_optimisation_models import HedgeOptimisationRunSummary
from commodity_analytics.historical_risk import calculate_var_es
from commodity_analytics.limit_monitoring import (
    _capture as _capture_upstream, _check_upstream_provenance, _contracts, _row, _rows,
    _source_lineage, _Failure as _UpstreamFailure,
)
from commodity_analytics.parametric_controls import DATASETS, RUN_DATASETS, fingerprint
from commodity_analytics.stage5i_config import Stage5IConfig, utc_timestamp
from commodity_analytics.stage5j_config import (
    CONFIG, OPTIONS, Stage5JConfig, load_hedge_artifact,
)
from commodity_analytics.volatility_controls import PARAMETRIC_DATASETS


class Stage5JSchemaError(RuntimeError):
    """Stage 5J cannot safely persist its failure evidence."""


class _Failure(Exception):
    def __init__(self, control: str, message: str):
        super().__init__(message)
        self.control = control


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _digest(value: object) -> str:
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _close(a: float, b: float, *, objective: bool = False) -> bool:
    absolute = 1e-6 if objective else 1e-7
    return math.isfinite(a) and math.isfinite(b) and abs(a - b) <= absolute + 1e-9 * max(abs(a), abs(b))


def _fix(value: float, absolute: float) -> float:
    return absolute + 1e-9 * abs(value)


def _require(condition: bool, control: str, message: str) -> None:
    if not condition:
        raise _Failure(control, message)


def _check_highs(status: highspy.HighsStatus, context: str) -> None:
    if status != highspy.HighsStatus.kOk:
        raise _Failure("solver_status", f"HiGHS {context}: {status}")


_EVIDENCE_COLUMNS = {
    "hedge_optimisation_run_summary": (
        "hedge_optimisation_run_id requested_parametric_run_id parametric_run_id valuation_run_id "
        "exposure_run_id replay_run_id historical_risk_run_id portfolio_id valuation_date "
        "monitoring_cutoff_utc configuration_hash configuration_snapshot universe_hash universe_snapshot "
        "mandate_hash mandate_snapshot execution_identity rerun_version rerun_reason coverage_status "
        "coverage_label eligible_count position_count universe_count cost_budget_present run_status started_at completed_at"
    ),
    "hedge_optimisation_inputs": (
        "hedge_optimisation_run_id dataset_name source_run_id selection_scope record_count "
        "content_fingerprint presence_status status_reason"
    ),
    "hedge_optimisation_controls": "hedge_optimisation_run_id control_name status evidence",
    "hedge_optimisation_solver_run": (
        "hedge_optimisation_run_id solver_status package_version highs_version python_version "
        "platform architecture binary_fingerprint options_json evidence"
    ),
    "hedge_optimisation_solver_steps": (
        "hedge_optimisation_run_id step_index step_name instrument_id solver_status objective_value "
        "independently_computed_value model_fingerprint solution_fingerprint evidence"
    ),
    "hedge_optimisation_issues": "hedge_optimisation_run_id issue_id issue_code evidence",
}
_EVIDENCE_KEYS = {
    "hedge_optimisation_run_summary": ("hedge_optimisation_run_id",),
    "hedge_optimisation_inputs": ("hedge_optimisation_run_id", "dataset_name"),
    "hedge_optimisation_controls": ("hedge_optimisation_run_id", "control_name"),
    "hedge_optimisation_solver_run": ("hedge_optimisation_run_id",),
    "hedge_optimisation_solver_steps": ("hedge_optimisation_run_id", "step_index"),
    "hedge_optimisation_issues": ("hedge_optimisation_run_id", "issue_id"),
}
_EVIDENCE_REQUIRED = {
    "hedge_optimisation_run_summary": (
        "requested_parametric_run_id monitoring_cutoff_utc configuration_hash configuration_snapshot "
        "rerun_version eligible_count position_count universe_count run_status started_at"
    ),
    "hedge_optimisation_inputs": "hedge_optimisation_run_id dataset_name presence_status",
    "hedge_optimisation_controls": "hedge_optimisation_run_id control_name status evidence",
    "hedge_optimisation_solver_run": "solver_status evidence",
    "hedge_optimisation_solver_steps": "hedge_optimisation_run_id step_index step_name solver_status evidence",
    "hedge_optimisation_issues": "hedge_optimisation_run_id issue_id issue_code evidence",
}
_EVIDENCE_NULLABLE = {
    "hedge_optimisation_run_summary": (
        "parametric_run_id valuation_run_id exposure_run_id replay_run_id historical_risk_run_id "
        "portfolio_id valuation_date universe_hash universe_snapshot mandate_hash mandate_snapshot "
        "execution_identity rerun_reason coverage_status coverage_label cost_budget_present completed_at"
    ),
    "hedge_optimisation_inputs": "source_run_id selection_scope record_count content_fingerprint status_reason",
    "hedge_optimisation_controls": "",
    "hedge_optimisation_solver_run": (
        "package_version highs_version python_version platform architecture binary_fingerprint options_json"
    ),
    "hedge_optimisation_solver_steps": (
        "instrument_id objective_value independently_computed_value model_fingerprint solution_fingerprint"
    ),
    "hedge_optimisation_issues": "",
}
_SUMMARY_FOREIGN_KEYS = {
    ("parametric_risk_run_summary", (("parametric_run_id", "parametric_run_id"),)),
    ("parametric_risk_run_summary", (("parametric_run_id", "parametric_run_id"), ("replay_run_id", "replay_run_id"))),
    ("parametric_risk_run_summary", (("parametric_run_id", "parametric_run_id"), ("historical_risk_run_id", "historical_risk_run_id"))),
    ("valuation_runs", (("valuation_run_id", "run_id"),)),
    ("exposure_run_summary", (("exposure_run_id", "run_id"),)),
    ("pnl_run_summary", (("replay_run_id", "run_id"),)),
    ("historical_risk_run_summary", (("historical_risk_run_id", "run_id"),)),
}
_SUMMARY_PARENTS = {
    "parametric_risk_run_summary": ("parametric_run_id", "replay_run_id", "historical_risk_run_id"),
    "valuation_runs": ("run_id",),
    "exposure_run_summary": ("run_id",),
    "pnl_run_summary": ("run_id",),
    "historical_risk_run_summary": ("run_id",),
}
_UPSTREAM_COLUMNS = {
    "run_manifest": "run_id run_status",
    "valuation_runs": "run_id portfolio_id valuation_date reporting_currency",
    "valuation_contract_results": "run_id contract_id outcome_status total_value_eur total_value_chf",
    "valuation_delivery_results": (
        "run_id contract_id delivery_month valuation_date fx_date market_id direction_sign "
        "quantity_mwh value_eur value_chf fx_rate_chf_per_eur"
    ),
    "exposure_run_summary": (
        "run_id coverage_status is_reconciled blocking_control_count selected_contract_count contract_exposure_count"
    ),
    "contract_exposures": (
        "run_id contract_id contract_status delivery_status direction market_id outcome_status "
        "buy_quantity_mwh sell_quantity_mwh net_mwh absolute_gross_mwh net_value_eur net_value_chf"
    ),
    "contracts": (
        "contract_id portfolio_id risk_inclusion_flag delivery_start_month delivery_end_month"
    ),
    "contract_delivery_periods": "contract_id delivery_month quantity_mwh period_status",
    "pnl_run_summary": "run_id coverage_status is_reconciled historical_start_date",
    "pnl_scenarios": "run_id scenario_index scenario_date fx_return factor_returns_json",
    "pnl_aggregations": (
        "run_id scenario_index aggregation_level aggregation_key commodity contract_count valued_contract_count "
        "excluded_contract_count unsupported_contract_count blocked_contract_count pnl_eur pnl_chf"
    ),
    "historical_risk_run_summary": "run_id coverage_status is_reconciled historical_start_date",
    "historical_risk_inputs": "run_id dataset_name record_count content_fingerprint",
    "historical_risk_group_coverage": (
        "run_id aggregation_level aggregation_key coverage_status coverage_policy_version member_contract_count "
        "active_risk_bearing_count valued_active_count unsupported_active_count blocked_active_count "
        "excluded_inactive_count out_of_scope_valued_count"
    ),
    "calendar": "calendar_date",
    "forward_curves": "valuation_date market_id delivery_month curve_rank forward_price_eur_mwh",
    "fx_rates": "fx_date quote_convention rate_chf_per_eur",
    "markets": "market_id commodity",
    "parametric_risk_run_summary": (
        "parametric_run_id valuation_run_id exposure_run_id replay_run_id historical_risk_run_id "
        "valuation_date run_status is_reconciled"
    ),
    "parametric_risk_inputs": "parametric_run_id dataset_name presence_status record_count content_fingerprint",
    "parametric_risk_factors": "parametric_run_id factor_id factor_ordinal market_id curve_rank base_value",
    "parametric_group_sensitivities": (
        "parametric_run_id aggregation_level aggregation_key factor_id signed_mwh coefficient_eur coefficient_chf coverage_status"
    ),
    "parametric_risk_group_coverage": (
        "parametric_run_id aggregation_level aggregation_key coverage_status coverage_policy_version "
        "member_contract_count active_risk_bearing_count valued_active_count unsupported_active_count "
        "blocked_active_count excluded_inactive_count out_of_scope_valued_count"
    ),
    "books": "book_id portfolio_id",
    "hedge_relationships": "hedge_relationship_id portfolio_id",
}
_UPSTREAM_VIEWS = {
    "exposure_run_reconciliation": "run_id is_reconciled",
    "historical_risk_run_reconciliation": "run_id is_reconciled",
    "parametric_risk_run_reconciliation": "parametric_run_id is_reconciled",
    "historical_var_es_reporting": (
        "run_id aggregation_level aggregation_key currency confidence_level coverage_status "
        "value_at_risk_loss expected_shortfall_loss"
    ),
}
_INTEGER_COLUMNS = frozenset((
    "active_risk_bearing_count blocked_active_count blocked_contract_count blocking_control_count "
    "contract_count contract_exposure_count cost_budget_present curve_rank direction_sign eligible_count "
    "excluded_contract_count excluded_inactive_count factor_ordinal is_reconciled issue_id member_contract_count "
    "out_of_scope_valued_count position_count record_count rerun_version risk_inclusion_flag scenario_index "
    "selected_contract_count step_index universe_count unsupported_active_count unsupported_contract_count "
    "valued_active_count valued_contract_count"
).split())
_REAL_COLUMNS = frozenset((
    "absolute_gross_mwh base_value buy_quantity_mwh coefficient_chf coefficient_eur forward_price_eur_mwh "
    "fx_rate_chf_per_eur fx_return independently_computed_value net_mwh net_value_chf net_value_eur "
    "objective_value pnl_chf pnl_eur quantity_mwh rate_chf_per_eur sell_quantity_mwh signed_mwh "
    "total_value_chf total_value_eur value_chf value_eur"
).split())


def _column_affinity(declared_type: str) -> str:
    declared_type = declared_type.upper()
    if "INT" in declared_type:
        return "INTEGER"
    if any(part in declared_type for part in ("CHAR", "CLOB", "TEXT")):
        return "TEXT"
    if any(part in declared_type for part in ("REAL", "FLOA", "DOUB")):
        return "REAL"
    return "OTHER"


def _schema_probe(connection: sqlite3.Connection, name: str, kind: str, columns: str) -> str | None:
    actual = connection.execute(
        "SELECT type FROM sqlite_master WHERE name=? AND type IN ('table', 'view')", (name,),
    ).fetchone()
    if actual is not None and actual[0] != kind:
        return f"expected {kind} {name}, found {actual[0]}"
    projection = ", ".join(f't."{column}"' for column in columns.split()) or "t.*"
    try:
        connection.execute(f'SELECT {projection} FROM "{name}" AS t LIMIT 0')
    except sqlite3.OperationalError as error:
        if error.sqlite_errorcode != sqlite3.SQLITE_ERROR:
            raise
        message = str(error)
        if not any(text in message.lower() for text in ("no such table", "no such column", "malformed")):
            raise
        return message
    if kind == "table":
        info = {row[1]: row[2].upper() for row in connection.execute(f'PRAGMA table_info("{name}")')}
        for column in columns.split():
            expected = "INTEGER" if column in _INTEGER_COLUMNS else "REAL" if column in _REAL_COLUMNS else "TEXT"
            if _column_affinity(info[column]) != expected:
                return f"incompatible type for {name}.{column}: expected {expected}, found {info[column]}"
    return None


def _schema_preflight(connection: sqlite3.Connection) -> tuple[str, str] | None:
    for name, columns in _EVIDENCE_COLUMNS.items():
        diagnostic = _schema_probe(connection, name, "table", columns)
        if diagnostic:
            raise Stage5JSchemaError(f"Stage 5J evidence infrastructure {name}: {diagnostic}")
        info = connection.execute(f'PRAGMA table_info("{name}")').fetchall()
        keys = tuple(row[1] for row in sorted(info, key=lambda row: row[5]) if row[5])
        if keys != _EVIDENCE_KEYS[name]:
            raise Stage5JSchemaError(f"Stage 5J evidence infrastructure {name}: incompatible primary key")
        nullable = {row[1] for row in info if not row[3]}
        missing_not_null = set(_EVIDENCE_REQUIRED[name].split()) & nullable
        if missing_not_null:
            raise Stage5JSchemaError(
                f"Stage 5J evidence infrastructure {name}: nullable required column {sorted(missing_not_null)[0]}"
            )
        unexpected_not_null = set(_EVIDENCE_NULLABLE[name].split()) - nullable
        if unexpected_not_null:
            raise Stage5JSchemaError(
                f"Stage 5J evidence infrastructure {name}: non-nullable column {sorted(unexpected_not_null)[0]}"
            )
        extra_required = sorted(
            row[1] for row in info
            if row[1] not in columns.split() and row[3] and row[4] is None
        )
        if extra_required:
            raise Stage5JSchemaError(
                f"Stage 5J evidence infrastructure {name}: unexpected required column {extra_required[0]}"
            )
        foreign_keys: dict[int, tuple[str, list[tuple[str, str | None]]]] = {}
        for row in connection.execute(f'PRAGMA foreign_key_list("{name}")'):
            if row[0] not in foreign_keys:
                foreign_keys[row[0]] = (row[2], [])
            foreign_keys[row[0]][1].append((row[3], row[4]))
        references = {(parent, tuple(columns)) for parent, columns in foreign_keys.values()}
        required = _SUMMARY_FOREIGN_KEYS if name == "hedge_optimisation_run_summary" else {
            ("hedge_optimisation_run_summary", (("hedge_optimisation_run_id", None),))
        }
        if not required <= references:
            raise Stage5JSchemaError(f"Stage 5J evidence infrastructure {name}: incompatible foreign keys")
    for trigger in ("hedge_run_initial", "hedge_run_immutable_update", "hedge_run_immutable_delete", "hedge_run_failed"):
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name=? AND tbl_name='hedge_optimisation_run_summary'",
            (trigger,),
        ).fetchone() is None:
            raise Stage5JSchemaError(f"Stage 5J evidence infrastructure: missing trigger {trigger}")
    for name, columns in _SUMMARY_PARENTS.items():
        diagnostic = _schema_probe(connection, name, "table", " ".join(columns))
        if diagnostic:
            raise Stage5JSchemaError(f"Stage 5J summary foreign-key parent {name}: {diagnostic}")
    try:
        connection.execute("""
            EXPLAIN INSERT INTO hedge_optimisation_run_summary (
              hedge_optimisation_run_id, requested_parametric_run_id, monitoring_cutoff_utc,
              configuration_hash, configuration_snapshot, rerun_version, rerun_reason, run_status, started_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'RUNNING', ?)
        """, ("probe", "probe", "probe", "0" * 64, "{}", 0, None, "probe"))
        connection.execute("""
            EXPLAIN UPDATE hedge_optimisation_run_summary SET run_status='FAILED', completed_at='probe'
            WHERE hedge_optimisation_run_id='probe'
        """)
    except sqlite3.OperationalError as error:
        if error.sqlite_errorcode != sqlite3.SQLITE_ERROR:
            raise
        message = str(error)
        if not any(text in message.lower() for text in ("no such table", "no such column", "foreign key mismatch", "malformed")):
            raise
        raise Stage5JSchemaError(f"Stage 5J evidence infrastructure incompatible: {message}") from error
    for name in INPUT_DATASETS:
        if name in ARTIFACTS:
            continue
        columns = _UPSTREAM_COLUMNS.get(name, "")
        if name in RUN_DATASETS or name == "historical_var_es":
            columns += " run_id"
        elif name in PARAMETRIC_DATASETS:
            columns += " parametric_run_id"
        diagnostic = _schema_probe(connection, name, "table", columns)
        if diagnostic:
            return name, diagnostic
        if name in DATASETS or name in PARAMETRIC_DATASETS or name in ("historical_var_es", "books", "hedge_relationships"):
            info = connection.execute(f'PRAGMA table_info("{name}")').fetchall()
            if not any(row[5] for row in info):
                return name, f"Dataset {name} has no primary key"
    for name, columns in _UPSTREAM_VIEWS.items():
        diagnostic = _schema_probe(connection, name, "view", columns)
        if diagnostic:
            return name, diagnostic
    return None


class _Solver:
    def __init__(
        self, instruments: list[dict[str, Any]], base_chf: np.ndarray,
        hedge_chf: np.ndarray, fx: float, mandate: dict[str, Any],
    ):
        self.instruments = instruments
        self.n = len(instruments)
        self.scenarios = len(base_chf)
        self.t = 2 * self.n
        self.z = self.t + 1
        self.size = self.z + self.scenarios
        self.h = highspy.Highs()
        for name, value in OPTIONS.items():
            _check_highs(self.h.setOptionValue(name, value), f"setting {name}")
            status, actual = self.h.getOptionValue(name)
            _check_highs(status, f"reading {name}")
            _require(actual == value, "solver_status", f"HiGHS changed option {name}")
        lower = np.zeros(self.size)
        upper = np.full(self.size, highspy.kHighsInf)
        lower[self.t] = -highspy.kHighsInf
        for i, item in enumerate(instruments):
            measured = item["measured"]
            upper[i] = min(float(item["buy_cap_mwh"]), max(-measured, 0.0))
            upper[self.n + i] = min(float(item["sell_cap_mwh"]), max(measured, 0.0))
        _check_highs(self.h.addVars(self.size, lower, upper), "adding variables")
        self.bounds = upper[:2 * self.n].copy()
        self.model_rows: list[tuple[str, float, float, list[float]]] = []
        self.position_rows: list[tuple[str, float, float, np.ndarray]] = []
        for i, item in enumerate(instruments):
            x = self._vector()
            x[i], x[self.n + i] = 1.0, -1.0
            minimum = float(item["post_position_min_mwh"]) - item["physical"]
            maximum = float(item["post_position_max_mwh"]) - item["physical"]
            self._add(f"position:{item['instrument_id']}", minimum, maximum, x)
            self.position_rows.append((item["instrument_id"], minimum, maximum, x))
        self.gross = self._vector()
        self.gross[:2 * self.n] = 1.0
        self.cost = self._vector()
        for i, item in enumerate(instruments):
            self.cost[i] = self.cost[self.n + i] = float(item["transaction_cost_eur_per_mwh"]) * fx
        self.es = self._vector()
        self.es[self.t] = 1.0
        self.es[self.z:] = 1.0 / 7.82
        self._add("aggregate_volume", -highspy.kHighsInf, float(mandate["aggregate_trade_cap_mwh"]), self.gross)
        if mandate["transaction_cost_budget_chf"] is not None:
            self._add("cost_budget", -highspy.kHighsInf, float(mandate["transaction_cost_budget_chf"]), self.cost)
        for s in range(self.scenarios):
            row = self._vector()
            row[:self.n] = hedge_chf[s]
            row[self.n:2 * self.n] = -hedge_chf[s]
            row[self.t] = 1.0
            row[self.z + s] = 1.0
            self._add(f"scenario:{s + 1}", -float(base_chf[s]), highspy.kHighsInf, row)
        self.base_chf, self.hedge_chf = base_chf, hedge_chf
        self.steps: list[dict[str, Any]] = []
        self.locks: list[tuple[str, float, np.ndarray]] = []

    def _vector(self) -> np.ndarray:
        return np.zeros(self.size, dtype=np.float64)

    def _add(self, name: str, lower: float, upper: float, row: np.ndarray) -> None:
        indices = np.flatnonzero(row).astype(np.int32)
        values = row[indices].astype(np.float64)
        _require(np.isfinite(values).all()
                 and (not len(values) or (np.min(np.abs(values)) > 1e-9 and np.max(np.abs(values)) < 1e15))
                 and (lower == -highspy.kHighsInf or abs(lower) < 1e15)
                 and (upper == highspy.kHighsInf or abs(upper) < 1e15),
                 "constraint_validity", f"Model values outside HiGHS finite thresholds in {name}")
        _check_highs(self.h.addRow(lower, upper, len(indices), indices, values), f"adding {name}")
        self.model_rows.append((name, lower, upper, row.tolist()))

    def _run(self, name: str, objective: np.ndarray, instrument_id: str | None = None) -> tuple[np.ndarray, float]:
        for column, cost in enumerate(objective):
            _check_highs(self.h.changeColCost(column, float(cost)), f"objective column {column}")
        serial_rows = [
            (row_name, "-inf" if lower == -highspy.kHighsInf else lower,
             "inf" if upper == highspy.kHighsInf else upper, values)
            for row_name, lower, upper, values in self.model_rows
        ]
        model_fingerprint = _digest({"rows": serial_rows, "bounds": self.bounds.tolist(), "objective": objective.tolist()})
        status = self.h.run()
        model_status = self.h.getModelStatus()
        step: dict[str, Any] = {
            "step_name": name, "instrument_id": instrument_id, "status": str(model_status),
            "objective": None, "independent": None, "model_fingerprint": model_fingerprint,
            "solution_fingerprint": None, "evidence": f"run={status}; model={model_status}",
        }
        self.steps.append(step)
        _require(status == highspy.HighsStatus.kOk and model_status == highspy.HighsModelStatus.kOptimal,
                 "solver_status", step["evidence"])
        solution = np.asarray(self.h.getSolution().col_value, dtype=np.float64)
        _require(len(solution) == self.size and np.isfinite(solution).all(), "solver_status", "Invalid solver solution")
        value = float(np.dot(objective, solution))
        reported = float(self.h.getObjectiveValue())
        _require(_close(value, reported, objective=True), "objective_constraint_reconciliation",
                 f"Objective does not reconcile for {name}")
        for row_name, lower, upper, values in self.model_rows:
            observed = float(np.dot(np.asarray(values), solution))
            _require((lower == -highspy.kHighsInf or observed >= lower or _close(observed, lower))
                     and (upper == highspy.kHighsInf or observed <= upper or _close(observed, upper)),
                     "objective_constraint_reconciliation", f"Constraint violated: {row_name}")
        _require(np.all(solution[:2 * self.n] >= -1e-7)
                 and np.all(solution[:2 * self.n] <= self.bounds + 1e-7)
                 and np.all(solution[self.z:] >= -1e-7),
                 "objective_constraint_reconciliation", "Variable bounds violated")
        step.update(status="OPTIMAL", objective=reported, independent=value,
                    solution_fingerprint=_digest(solution.tolist()))
        return solution, value

    def solve(self) -> tuple[np.ndarray, float, float, float]:
        solution, optimum_es = self._run("ES", self.es)
        pnl = self.base_chf + self.hedge_chf @ (solution[:self.n] - solution[self.n:2 * self.n])
        _require(_close(calculate_var_es(pnl.tolist(), 0.99)[1], optimum_es, objective=True),
                 "objective_constraint_reconciliation", "Primary ES differs from fractional-tail ES")
        self._lock("ES_OPTIMUM_LOCK", optimum_es + _fix(optimum_es, 1e-6), self.es)
        _, optimum_cost = self._run("COST", self.cost)
        self._lock("COST_OPTIMUM_LOCK", optimum_cost + _fix(optimum_cost, 1e-6), self.cost)
        _, optimum_gross = self._run("GROSS", self.gross)
        self._lock("GROSS_OPTIMUM_LOCK", optimum_gross + _fix(optimum_gross, 1e-7), self.gross)
        for i, item in enumerate(self.instruments):
            objective = self._vector()
            objective[i], objective[self.n + i] = 1.0, -1.0
            solution, optimum = self._run("TIE_BREAK", objective, item["instrument_id"])
            if i + 1 < self.n:
                self._lock(f"TIE_BREAK:{item['instrument_id']}", optimum + _fix(optimum, 1e-7), objective)
        x = solution[:self.n] - solution[self.n:2 * self.n]
        solution[:self.n] = np.maximum(x, 0.0)
        solution[self.n:2 * self.n] = np.maximum(-x, 0.0)
        for name, bound, vector in self.locks:
            observed = float(np.dot(vector, solution))
            _require(observed <= bound or _close(observed, bound),
                     "objective_constraint_reconciliation", f"Final lock violated: {name}")
        final_es = calculate_var_es((self.base_chf + self.hedge_chf @ x).tolist(), 0.99)[1]
        _require(abs(final_es - optimum_es) <= _fix(optimum_es, 1e-6)
                 + 1e-6 + 1e-9 * max(abs(final_es), abs(optimum_es)),
                 "objective_constraint_reconciliation", "Final ES differs from primary optimum")
        return solution, optimum_es, optimum_cost, optimum_gross

    def _lock(self, name: str, upper: float, vector: np.ndarray) -> None:
        self._add(name, -highspy.kHighsInf, upper, vector)
        self.locks.append((name, upper, vector.copy()))


def _capture(
    connection: sqlite3.Connection, ids: dict[str, str | None],
    base: dict[str, Any], sources: dict[str, dict[str, Any]],
) -> dict[str, tuple[int, str, str | None, str]]:
    required = set(DATASETS) | set(PARAMETRIC_DATASETS) | {"historical_var_es", "contract_delivery_periods"}
    result = _capture_upstream(connection, ids, base, sources, required)
    for name in ("books", "hedge_relationships"):
        columns = connection.execute(f"PRAGMA table_info({name})").fetchall()
        primary = [r[1] for r in sorted(columns, key=lambda r: r[5]) if r[5]]
        _require(bool(primary), "input_provenance", f"{name} has no primary key")
        count, digest = fingerprint(iter(connection.execute(
            f"SELECT * FROM {name} WHERE portfolio_id = ? ORDER BY {', '.join(primary)}",
            (base["portfolio_id"],),
        )))
        result[name] = (count, digest, None, f"portfolio_id={base['portfolio_id']}")
    return result


def _positions(
    connection: sqlite3.Connection, base: dict[str, Any], contracts: list[dict[str, Any]],
) -> dict[tuple[str, str], dict[str, float]]:
    members = {row["contract_id"]: row for row in contracts}
    periods = _rows(connection, """
        SELECT p.* FROM contract_delivery_periods p JOIN contracts c USING (contract_id)
        WHERE c.portfolio_id = ? ORDER BY p.contract_id, p.delivery_month
    """, (base["portfolio_id"],))
    result: dict[tuple[str, str], dict[str, float]] = {}
    for period in periods:
        contract = members.get(period["contract_id"])
        _require(contract is not None, "physical_quantities", "Delivery period has no exposure contract")
        if contract["contract_status"] != "OPEN" or contract["risk_inclusion_flag"] != 1 or period["period_status"] != "PLANNED":
            continue
        outcome = contract["outcome_status"]
        _require(outcome in ("VALUED", "UNSUPPORTED"), "population_coverage", "Active contract has a blocked or excluded valuation")
        sign = 1 if contract["direction"] == "BUY" else -1
        key = (contract["market_id"], period["delivery_month"])
        position = result.setdefault(key, {"total": 0.0, "supported": 0.0, "unsupported": 0.0})
        quantity = sign * float(period["quantity_mwh"])
        position["total"] += quantity
        position["supported" if outcome == "VALUED" else "unsupported"] += quantity
    for key, position in result.items():
        _require(_close(position["total"], position["supported"] + position["unsupported"]),
                 "physical_quantities", f"Physical population mismatch: {key}")
    return result


def _source_data(
    connection: sqlite3.Connection, base: dict[str, Any], parametric_id: str,
    universe: dict[str, Any], mandate: dict[str, Any],
) -> dict[str, Any]:
    portfolio, source_id = base["portfolio_id"], base["run_id"]
    coverage = _row(connection, """
        SELECT * FROM historical_risk_group_coverage
        WHERE run_id = ? AND aggregation_level = 'PORTFOLIO' AND aggregation_key = ?
    """, (source_id, portfolio))
    _require(coverage is not None, "population_coverage", "Portfolio coverage is missing")
    assert coverage is not None
    status = coverage["coverage_status"]
    _require(status in ("FULLY_MEASURED", "PARTIALLY_MEASURED"), "population_coverage",
             f"Portfolio coverage {status} cannot be optimised")
    _require(status != "PARTIALLY_MEASURED" or mandate["allow_measured_subset"],
             "population_coverage", "Mandate does not permit measured-subset optimisation")
    parametric_coverage = _row(connection, """
        SELECT * FROM parametric_risk_group_coverage
        WHERE parametric_run_id = ? AND aggregation_level = 'PORTFOLIO' AND aggregation_key = ?
    """, (parametric_id, portfolio))
    coverage_fields = (
        "coverage_status", "coverage_policy_version", "member_contract_count", "active_risk_bearing_count",
        "valued_active_count", "unsupported_active_count", "blocked_active_count",
        "excluded_inactive_count", "out_of_scope_valued_count",
    )
    _require(parametric_coverage is not None
             and all(parametric_coverage[name] == coverage[name] for name in coverage_fields),
             "population_coverage", "Stage 5D and Stage 5C.1 portfolio coverage differ")
    label = "MEASURED_SUBSET_ONLY" if status == "PARTIALLY_MEASURED" else "FULL_MEASURED_PORTFOLIO"
    stage5i_config = Stage5IConfig("stage5i-1.0", "", "", 1e-9, 1e-10)
    try:
        contracts = _contracts(connection, base, stage5i_config)
    except _UpstreamFailure as error:
        raise _Failure("physical_quantities", str(error)) from error
    active = [r for r in contracts if r["contract_status"] == "OPEN" and r["risk_inclusion_flag"] == 1]
    _require(len(contracts) == coverage["member_contract_count"]
             and len(active) == coverage["active_risk_bearing_count"]
             and sum(r["outcome_status"] == "VALUED" for r in active) == coverage["valued_active_count"]
             and sum(r["outcome_status"] == "UNSUPPORTED" for r in active) == coverage["unsupported_active_count"]
             and coverage["blocked_active_count"] == 0 and coverage["out_of_scope_valued_count"] == 0,
             "population_coverage", "Stage 5C.1 coverage does not match contract population")
    positions = _positions(connection, base, contracts)
    factors = _rows(connection, """
        SELECT f.*, s.signed_mwh, s.coefficient_eur, s.coefficient_chf, s.coverage_status
        FROM parametric_risk_factors f JOIN parametric_group_sensitivities s
          ON f.parametric_run_id = s.parametric_run_id AND f.factor_id = s.factor_id
        WHERE f.parametric_run_id = ? AND s.aggregation_level = 'PORTFOLIO'
          AND s.aggregation_key = ? ORDER BY f.factor_ordinal
    """, (parametric_id, portfolio))
    expected_factors = [f"{market}:{rank}" for market in ("APN", "APS", "HGG", "AGH") for rank in range(1, 25)] + ["EUR_CHF"]
    _require(len(factors) == 97 and [r["factor_ordinal"] for r in factors] == list(range(1, 98))
             and [r["factor_id"] for r in factors] == expected_factors
             and all(r["coverage_status"] == status for r in factors),
             "sensitivity_reconciliation", "Ordered 97-factor portfolio sensitivities are incomplete")
    _require(all(isinstance(r[name], (int, float)) and math.isfinite(r[name])
                 for r in factors for name in ("base_value", "coefficient_eur", "coefficient_chf"))
             and all(isinstance(r["signed_mwh"], (int, float)) and math.isfinite(r["signed_mwh"])
                     for r in factors[:-1]),
             "sensitivity_reconciliation", "Missing or non-finite portfolio sensitivity")
    curves = _rows(connection, "SELECT * FROM forward_curves WHERE valuation_date = ? ORDER BY market_id, curve_rank", (base["valuation_date"],))
    _require(len(curves) == 96, "market_data_units", "Valuation-date curve is incomplete")
    curves_by_key = {(r["market_id"], r["delivery_month"]): r for r in curves}
    factors_by_key = {(r["market_id"], r["curve_rank"]): r for r in factors[:-1]}
    fx = float(factors[-1]["base_value"])
    fx_source = _row(connection, "SELECT * FROM fx_rates WHERE fx_date = ?", (base["valuation_date"],))
    _require(math.isfinite(fx) and fx > 0 and fx_source is not None
             and fx_source["quote_convention"] == "CHF_PER_EUR"
             and _close(fx, float(fx_source["rate_chf_per_eur"])),
             "market_data_units", "Invalid CHF_PER_EUR factor")
    measured_value = sum(float(r["valuation_eur"]) for r in active if r["outcome_status"] == "VALUED")
    _require(factors[-1]["signed_mwh"] is None and _close(float(factors[-1]["coefficient_eur"]), 0.0)
             and _close(float(factors[-1]["coefficient_chf"]), measured_value * fx),
             "sensitivity_reconciliation", "FX sensitivity differs from valued portfolio MTM")
    _require(all(not value["supported"] or key in curves_by_key for key, value in positions.items()),
             "sensitivity_reconciliation", "Valued position is missing a Stage 5D factor")
    for curve in curves:
        factor = factors_by_key.get((curve["market_id"], curve["curve_rank"]))
        key = (curve["market_id"], curve["delivery_month"])
        measured = positions.get(key, {}).get("supported", 0.0)
        _require(factor is not None and _close(float(factor["base_value"]), float(curve["forward_price_eur_mwh"]))
                 and _close(float(factor["signed_mwh"]), measured)
                 and _close(float(factor["coefficient_eur"]), measured * float(curve["forward_price_eur_mwh"]))
                 and _close(float(factor["coefficient_chf"]), measured * float(curve["forward_price_eur_mwh"]) * fx),
                 "sensitivity_reconciliation", f"Factor sensitivity mismatch: {key}")
    books = {r["book_id"] for r in _rows(connection, "SELECT book_id FROM books WHERE portfolio_id = ?", (portfolio,))}
    markets = {r["market_id"]: r for r in _rows(connection, "SELECT * FROM markets", ())}
    eligible: list[dict[str, Any]] = []
    instruments: list[dict[str, Any]] = []
    for source in universe["instruments"]:
        instrument = dict(source)
        market = markets.get(instrument["market_id"])
        key = (instrument["market_id"], instrument["delivery_month"])
        curve = curves_by_key.get(key)
        _require(market is not None and market["commodity"] == instrument["commodity"]
                 and instrument["execution_book_id"] in books,
                 "direct_eligibility", f"Instrument market, commodity or execution book invalid: {instrument['instrument_id']}")
        if instrument["status"] == "INACTIVE":
            eligibility = "INACTIVE"
        else:
            _require(curve is not None and instrument["delivery_month"] > base["valuation_date"],
                     "direct_eligibility", f"Active instrument has no pre-delivery curve: {instrument['instrument_id']}")
            measured = positions.get(key, {}).get("supported", 0.0)
            eligibility = "ELIGIBLE" if measured != 0.0 else "ZERO_MEASURED_EXPOSURE"
            if eligibility == "ELIGIBLE":
                assert curve is not None
                instrument.update(
                    measured=measured, physical=positions[key]["total"],
                    price=float(curve["forward_price_eur_mwh"]),
                    factor_id=f"{curve['market_id']}:{curve['curve_rank']}",
                )
                eligible.append(instrument)
        instruments.append({"source": source, "eligibility": eligibility})
    _require(bool(eligible), "direct_eligibility", "No eligible direct hedge instruments")
    rows = _rows(connection, """
        SELECT s.scenario_index, s.scenario_date, s.fx_return, s.factor_returns_json,
               a.pnl_eur, a.pnl_chf, a.valued_contract_count, a.unsupported_contract_count
        FROM pnl_scenarios s JOIN pnl_aggregations a ON a.run_id = s.run_id AND a.scenario_index = s.scenario_index
        WHERE s.run_id = ? AND a.aggregation_level = 'PORTFOLIO' AND a.aggregation_key = ?
        ORDER BY s.scenario_index
    """, (source_id, portfolio))
    _require(len(rows) == 782 and [r["scenario_index"] for r in rows] == list(range(1, 783)),
             "scenario_completeness", "Expected 782 ordered portfolio replay scenarios")
    for row in rows:
        _require(row["valued_contract_count"] == coverage["valued_active_count"]
                 and row["unsupported_contract_count"] == coverage["unsupported_active_count"],
                 "baseline_reconciliation", "Scenario coverage population differs")
    returns = [json.loads(row["factor_returns_json"]) for row in rows]
    _require(all(set(row) == {f["factor_id"] for f in factors[:-1]} for row in returns),
             "scenario_completeness", "Scenario factor keys differ from Stage 5D")
    hedge_eur = np.asarray([
        [item["price"] * float(returns[s][item["factor_id"]]) for item in eligible]
        for s in range(len(rows))
    ])
    hedge_chf = hedge_eur * np.asarray([fx * (1.0 + float(row["fx_return"])) for row in rows])[:, None]
    pre_eur = np.asarray([float(row["pnl_eur"]) for row in rows])
    pre_chf = np.asarray([float(row["pnl_chf"]) for row in rows])
    _require(all(np.isfinite(array).all() for array in (hedge_eur, hedge_chf, pre_eur, pre_chf)),
             "scenario_completeness", "Non-finite scenario values")
    for currency, values in (("EUR", pre_eur), ("CHF", pre_chf)):
        for confidence, bps in ((0.95, 9500), (0.99, 9900)):
            risk = _row(connection, """
                SELECT coverage_status, value_at_risk_loss, expected_shortfall_loss
                FROM historical_var_es_reporting WHERE run_id = ? AND aggregation_level = 'PORTFOLIO'
                  AND aggregation_key = ? AND currency = ? AND confidence_level = ?
            """, (source_id, portfolio, currency, confidence))
            var, es, *_ = calculate_var_es(values.tolist(), confidence)
            _require(risk is not None and risk["coverage_status"] == status
                     and risk["value_at_risk_loss"] is not None and risk["expected_shortfall_loss"] is not None
                     and _close(var, risk["value_at_risk_loss"], objective=True)
                     and _close(es, risk["expected_shortfall_loss"], objective=True),
                     "baseline_reconciliation", "Stage 5C.1 historical risk differs")
    return dict(coverage=coverage, label=label, positions=positions, factors=factors, fx=fx,
                instruments=instruments, eligible=eligible, scenarios=rows, pre_eur=pre_eur,
                pre_chf=pre_chf, hedge_eur=hedge_eur, hedge_chf=hedge_chf)


def _insert_outputs(
    connection: sqlite3.Connection, run_id: str, data: dict[str, Any],
    solver: _Solver, solution: np.ndarray, mandate: dict[str, Any],
) -> None:
    label, eligible, fx = data["label"], data["eligible"], data["fx"]
    n = len(eligible)
    buys, sells = solution[:n], solution[n:2 * n]
    x = buys - sells
    coverage = data["coverage"]
    connection.execute("""
        INSERT INTO hedge_optimisation_coverage VALUES (?, 'KNOWN_COMPLETE', ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (run_id, coverage["coverage_status"], label, *(coverage[name] for name in (
        "member_contract_count", "active_risk_bearing_count", "valued_active_count",
        "unsupported_active_count", "blocked_active_count", "excluded_inactive_count",
        "out_of_scope_valued_count",
    ))))
    for instrument in data["instruments"]:
        source, eligibility = instrument["source"], instrument["eligibility"]
        connection.execute("INSERT INTO hedge_optimisation_instruments VALUES (?, ?, ?, ?, ?, ?)", (
            run_id, source["instrument_id"], label, _json(source), eligibility, eligibility,
        ))
    by_key = {(item["market_id"], item["delivery_month"]): float(x[i]) for i, item in enumerate(eligible)}
    for (market, month), position in sorted(data["positions"].items()):
        hedge = by_key.get((market, month), 0.0)
        connection.execute("INSERT INTO hedge_optimisation_positions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            run_id, market, month, label, position["total"], position["supported"], position["unsupported"],
            hedge, position["total"] + hedge, position["supported"] + hedge,
        ))
    for i, item in enumerate(eligible):
        cost = float(buys[i] + sells[i]) * float(item["transaction_cost_eur_per_mwh"]) * fx
        connection.execute("INSERT INTO hedge_optimisation_recommendations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            run_id, item["instrument_id"], label, float(buys[i]), float(sells[i]), float(x[i]),
            item["price"], fx, cost,
        ))
    hedge_eur = data["hedge_eur"] @ x
    hedge_chf = data["hedge_chf"] @ x
    post_eur = data["pre_eur"] + hedge_eur
    post_chf = data["pre_chf"] + hedge_chf
    for i, scenario in enumerate(data["scenarios"]):
        z = max(0.0, float(solution[solver.z + i]))
        slack = z + float(solution[solver.t]) + float(post_chf[i])
        _require(slack >= -1e-7 or _close(slack, 0), "post_hedge_reconciliation", "Epigraph constraint failed")
        connection.execute("INSERT INTO hedge_optimisation_scenarios VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            run_id, scenario["scenario_index"], scenario["scenario_date"], label,
            float(data["pre_eur"][i]), float(hedge_eur[i]), float(post_eur[i]),
            float(data["pre_chf"][i]), float(hedge_chf[i]), float(post_chf[i]), z, slack,
        ))
    factor_changes = {item["factor_id"]: (float(x[i]), float(x[i]) * item["price"]) for i, item in enumerate(eligible)}
    for factor in data["factors"]:
        is_fx = factor["factor_id"] == "EUR_CHF"
        delta_mwh, delta_eur = factor_changes.get(factor["factor_id"], (0.0, 0.0))
        pre_eur_factor = float(factor["coefficient_eur"])
        pre_chf_factor = float(factor["coefficient_chf"])
        pre_mwh = None if is_fx else float(factor["signed_mwh"])
        connection.execute("INSERT INTO hedge_optimisation_factor_exposure VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            run_id, factor["factor_id"], factor["factor_ordinal"], label,
            pre_mwh, None if is_fx else delta_mwh, None if is_fx else pre_mwh + delta_mwh,
            pre_eur_factor, delta_eur, pre_eur_factor + delta_eur,
            pre_chf_factor, delta_eur * fx, pre_chf_factor + delta_eur * fx,
        ))
    for currency, pre, post in (("EUR", data["pre_eur"], post_eur), ("CHF", data["pre_chf"], post_chf)):
        for confidence, bps in ((0.95, 9500), (0.99, 9900)):
            pre_var, pre_es, *_ = calculate_var_es(pre.tolist(), confidence)
            post_var, post_es, *_ = calculate_var_es(post.tolist(), confidence)
            connection.execute("INSERT INTO hedge_optimisation_risk VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
                run_id, currency, bps, label, pre_var, pre_es, post_var, post_es,
            ))
    constraints: list[tuple[str, str, str, float, float, float]] = []
    for i, item in enumerate(eligible):
        identifier = item["instrument_id"]
        for side, observed, bound in (("BUY_CAP", buys[i], solver.bounds[i]),
                                       ("SELL_CAP", sells[i], solver.bounds[n + i])):
            constraints.append((f"{side}:{identifier}", "VARIABLE_BOUND", "MWh", float(bound),
                                float(observed), float(bound - observed)))
        position = item["physical"] + x[i]
        lower, upper = float(item["post_position_min_mwh"]), float(item["post_position_max_mwh"])
        constraints.extend((
            (f"POSITION_MIN:{identifier}", "LINEAR_CONSTRAINT", "MWh", lower, float(position), float(position - lower)),
            (f"POSITION_MAX:{identifier}", "LINEAR_CONSTRAINT", "MWh", upper, float(position), float(upper - position)),
        ))
    gross = float(np.sum(buys + sells))
    cost = float(np.dot(solver.cost, solution))
    cap = float(mandate["aggregate_trade_cap_mwh"])
    constraints.append(("AGGREGATE_VOLUME", "LINEAR_CONSTRAINT", "MWh", cap, gross, cap - gross))
    if mandate["transaction_cost_budget_chf"] is not None:
        budget = float(mandate["transaction_cost_budget_chf"])
        constraints.append(("COST_BUDGET", "LINEAR_CONSTRAINT", "CHF", budget, cost, budget - cost))
    for name, bound, vector in solver.locks:
        observed = float(np.dot(vector, solution))
        unit = "CHF" if name in ("ES_OPTIMUM_LOCK", "COST_OPTIMUM_LOCK") else "MWh"
        constraints.append((name, "LINEAR_CONSTRAINT", unit, bound, observed, bound - observed))
    for identifier, kind, unit, bound, observed, slack in constraints:
        _require(slack >= 0 or _close(bound, observed), "objective_constraint_reconciliation",
                 f"Constraint violated after normalisation: {identifier}")
        connection.execute("INSERT INTO hedge_optimisation_constraints VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
            run_id, identifier, label, kind, unit, bound, observed, slack,
        ))
    _require(len(constraints) == 5 * n + 3 + int(mandate["transaction_cost_budget_chf"] is not None),
             "output_reconciliation", "Constraint count mismatch")


def _record_solver_steps(connection: sqlite3.Connection, run_id: str, solver: _Solver | None) -> None:
    if solver is None:
        return
    for index, step in enumerate(solver.steps, 1):
        connection.execute("INSERT INTO hedge_optimisation_solver_steps VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            run_id, index, step["step_name"], step["instrument_id"], step["status"], step["objective"],
            step["independent"], step["model_fingerprint"], step["solution_fingerprint"], step["evidence"],
        ))


def _solver_metadata() -> tuple[str, str, str, str, str, str, str]:
    package_version = importlib.metadata.version("highspy")
    _require(package_version == "1.10.0", "solver_status", "highspy version does not match approved pin")
    highs = highspy.Highs()
    for name, value in OPTIONS.items():
        _check_highs(highs.setOptionValue(name, value), f"setting {name}")
    options = highs.getOptions()
    effective: dict[str, Any] = {}
    for name in dir(options):
        if name.startswith("_"):
            continue
        value = getattr(options, name)
        if isinstance(value, (str, bool, int, float)):
            effective[name] = repr(value) if isinstance(value, float) and not math.isfinite(value) else value
    binary = Path(highspy._core.__file__)
    binary_fingerprint = hashlib.sha256(binary.read_bytes()).hexdigest()
    return package_version, highs.version(), sys.version, platform.platform(), platform.machine(), binary_fingerprint, _json(effective)


def run_hedge_optimisation(
    connection: sqlite3.Connection, hedge_optimisation_run_id: str, *, parametric_run_id: str,
    config: Stage5JConfig, synthetic_universe_path: str | Path | None,
    optimisation_mandate_path: str | Path | None, monitoring_cutoff_utc: str,
    rerun_version: int = 0, rerun_reason: str | None = None,
) -> HedgeOptimisationRunSummary:
    """Run the approved direct-hedge analysis, retaining controlled-failure evidence."""
    if (not isinstance(hedge_optimisation_run_id, str) or not hedge_optimisation_run_id.strip()
            or not isinstance(parametric_run_id, str) or not parametric_run_id.strip()
            or hedge_optimisation_run_id == parametric_run_id):
        raise ValueError("Distinct non-empty Stage 5J and Stage 5D run IDs are required")
    if isinstance(rerun_version, bool) or not isinstance(rerun_version, int) or rerun_version < 0:
        raise ValueError("rerun_version must be non-negative")
    if rerun_version and (not isinstance(rerun_reason, str) or not rerun_reason.strip()):
        raise ValueError("An intentional rerun requires a reason")
    cutoff = utc_timestamp(monitoring_cutoff_utc, "monitoring_cutoff_utc")
    cutoff_text = cutoff.isoformat(timespec="microseconds").replace("+00:00", "Z")
    if (json.loads(config.configuration_snapshot) != CONFIG
            or hashlib.sha256(config.configuration_snapshot.encode()).hexdigest() != config.configuration_hash):
        raise ValueError("Invalid Stage 5J technical configuration")
    if connection.in_transaction or connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise ValueError("Stage 5J requires foreign keys enabled and no active transaction")
    started = datetime.now(timezone.utc).isoformat()
    connection.execute("BEGIN IMMEDIATE")
    try:
        schema_failure = _schema_preflight(connection)
        connection.execute("""
            INSERT INTO hedge_optimisation_run_summary (
                hedge_optimisation_run_id, requested_parametric_run_id, monitoring_cutoff_utc,
                configuration_hash, configuration_snapshot, rerun_version, rerun_reason, run_status, started_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'RUNNING', ?)
        """, (hedge_optimisation_run_id, parametric_run_id, cutoff_text, config.configuration_hash,
              config.configuration_snapshot, rerun_version, rerun_reason, started))
        connection.executemany("""
            INSERT INTO hedge_optimisation_inputs
                (hedge_optimisation_run_id, dataset_name, presence_status, status_reason)
            VALUES (?, ?, 'NOT_EVALUATED', 'Not evaluated')
        """, [(hedge_optimisation_run_id, name) for name in INPUT_DATASETS])
        connection.executemany("INSERT INTO hedge_optimisation_controls VALUES (?, ?, 'NOT_EVALUATED', 'Not evaluated')",
                               [(hedge_optimisation_run_id, name) for name in CONTROL_NAMES])
        connection.execute("""
            INSERT INTO hedge_optimisation_solver_run
                (hedge_optimisation_run_id, solver_status, evidence) VALUES (?, 'NOT_STARTED', 'Not started')
        """, (hedge_optimisation_run_id,))
        passed: set[str] = set()
        failure: _Failure | None = None
        solver: _Solver | None = None
        data: dict[str, Any] | None = None
        try:
            artifacts: dict[str, Any] = {}
            for name, kind, path in (
                ("synthetic_hedge_universe", "universe", synthetic_universe_path),
                ("optimisation_mandate", "mandate", optimisation_mandate_path),
            ):
                if path is None:
                    connection.execute("""
                        UPDATE hedge_optimisation_inputs SET presence_status='MISSING', status_reason='Path not supplied'
                        WHERE hedge_optimisation_run_id=? AND dataset_name=?
                    """, (hedge_optimisation_run_id, name))
                    raise _Failure("artifact_schema", f"{name} path not supplied")
                try:
                    artifact = load_hedge_artifact(path, kind)
                except FileNotFoundError as error:
                    connection.execute("""
                        UPDATE hedge_optimisation_inputs SET presence_status='MISSING', status_reason=?
                        WHERE hedge_optimisation_run_id=? AND dataset_name=?
                    """, (str(error), hedge_optimisation_run_id, name))
                    raise _Failure("artifact_schema", f"{name} missing: {error}") from error
                except (ValueError, OSError, UnicodeError) as error:
                    raise _Failure("artifact_schema", f"Invalid {name}: {error}") from error
                artifacts[name] = artifact
                connection.execute("""
                    UPDATE hedge_optimisation_inputs SET presence_status='PRESENT', record_count=1,
                      content_fingerprint=?, selection_scope=?, status_reason=NULL
                    WHERE hedge_optimisation_run_id=? AND dataset_name=?
                """, (artifact.fingerprint, str(path), hedge_optimisation_run_id, name))
            passed.add("artifact_schema")
            universe_artifact, mandate_artifact = artifacts[ARTIFACTS[0]], artifacts[ARTIFACTS[1]]
            universe, mandate = universe_artifact.document, mandate_artifact.document
            _require(universe["portfolio_id"] == mandate["portfolio_id"]
                     and universe["universe_id"] == mandate["universe_id"]
                     and universe["version"] == mandate["universe_version"],
                     "artifact_approval", "Universe and mandate identities differ")
            for artifact in (universe, mandate):
                _require(artifact["effective_date"] <= mandate["valuation_date"] <= artifact["expiry_date"]
                         and utc_timestamp(artifact["approval"]["approved_at"], "approved_at") <= cutoff
                         and cutoff.date().isoformat() >= mandate["valuation_date"],
                         "artifact_approval", "Artifact is expired, not effective or not approved by cutoff")
            passed.add("artifact_approval")
            if schema_failure:
                name, diagnostic = schema_failure
                if name in INPUT_DATASETS and connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
                ).fetchone() is None:
                    connection.execute("""
                        UPDATE hedge_optimisation_inputs SET presence_status='MISSING', status_reason=?
                        WHERE hedge_optimisation_run_id=? AND dataset_name=?
                    """, (diagnostic, hedge_optimisation_run_id, name))
                raise _Failure("source_lineage", f"Upstream schema {name}: {diagnostic}")
            for name in INPUT_DATASETS:
                if name in ARTIFACTS:
                    continue
                if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is None:
                    connection.execute("""
                        UPDATE hedge_optimisation_inputs SET presence_status='MISSING',
                          status_reason='Required table missing' WHERE hedge_optimisation_run_id=? AND dataset_name=?
                    """, (hedge_optimisation_run_id, name))
                    raise _Failure("source_lineage", f"Required source table missing: {name}")
            parametric = _row(connection, "SELECT * FROM parametric_risk_run_summary WHERE parametric_run_id = ?", (parametric_run_id,))
            if parametric is None:
                connection.execute("""
                    UPDATE hedge_optimisation_inputs SET presence_status='MISSING', source_run_id=?,
                      status_reason='Requested source run missing' WHERE hedge_optimisation_run_id=?
                      AND dataset_name='parametric_risk_run_summary'
                """, (parametric_run_id, hedge_optimisation_run_id))
                raise _Failure("source_lineage", "Requested Stage 5D run is missing")
            stage5a_id = parametric["valuation_run_id"]
            ids = {"stage5a": stage5a_id, "historical": parametric["historical_risk_run_id"],
                   "parametric": parametric_run_id, "volatility": None, "monte_carlo": None, "stress": None}
            requirements = {"historical": True, "parametric": True, "monte_carlo": False,
                            "stress": False, "historical_results": True}
            try:
                base, sources = _source_lineage(connection, ids, requirements)
            except _UpstreamFailure as error:
                raise _Failure("source_lineage", str(error)) from error
            _require(base["portfolio_id"] == mandate["portfolio_id"] and base["valuation_date"] == mandate["valuation_date"],
                     "source_lineage", "Mandate portfolio or valuation date differs from upstream")
            passed.add("source_lineage")
            identity = _digest({"parametric_run_id": parametric_run_id, "cutoff": cutoff_text,
                                "configuration": config.configuration_hash, "universe": universe_artifact.fingerprint,
                                "mandate": mandate_artifact.fingerprint})
            previous = connection.execute("""
                SELECT MAX(rerun_version) FROM hedge_optimisation_run_summary
                WHERE execution_identity = ? AND run_status = 'SUCCESS'
            """, (identity,)).fetchone()[0]
            expected = 0 if previous is None else int(previous) + 1
            _require(rerun_version == expected, "source_lineage", f"Duplicate execution; expected rerun version {expected}")
            connection.execute("""
                UPDATE hedge_optimisation_run_summary SET parametric_run_id=?, valuation_run_id=?,
                  exposure_run_id=?, replay_run_id=?, historical_risk_run_id=?, portfolio_id=?, valuation_date=?,
                  universe_hash=?, universe_snapshot=?, mandate_hash=?, mandate_snapshot=?, execution_identity=?
                WHERE hedge_optimisation_run_id=?
            """, (parametric_run_id, stage5a_id, ids["stage5a"], ids["historical"], ids["historical"],
                  base["portfolio_id"], base["valuation_date"], universe_artifact.fingerprint, universe_artifact.snapshot,
                  mandate_artifact.fingerprint, mandate_artifact.snapshot, identity, hedge_optimisation_run_id))
            captured = _capture(connection, ids, base, sources)
            _require(set(captured) == set(INPUT_DATASETS) - set(ARTIFACTS), "input_provenance", "Incomplete source inventory")
            previous_run = connection.execute("""
                SELECT hedge_optimisation_run_id FROM hedge_optimisation_run_summary
                WHERE parametric_run_id=? AND run_status='SUCCESS'
                ORDER BY started_at, hedge_optimisation_run_id LIMIT 1
            """, (parametric_run_id,)).fetchone()
            if previous_run is not None:
                previous_inputs = _rows(connection, """
                    SELECT dataset_name, record_count, content_fingerprint
                    FROM hedge_optimisation_inputs WHERE hedge_optimisation_run_id=?
                """, (previous_run[0],))
                prior = {row["dataset_name"]: (row["record_count"], row["content_fingerprint"]) for row in previous_inputs}
                _require(all(prior.get(name) == (entry[0], entry[1]) for name, entry in captured.items()),
                         "input_provenance", "Sources changed since a previous successful Stage 5J snapshot")
            for name, (count, digest, source_id, scope) in captured.items():
                connection.execute("""
                    UPDATE hedge_optimisation_inputs SET presence_status='PRESENT', record_count=?,
                      content_fingerprint=?, source_run_id=?, selection_scope=?, status_reason=NULL
                    WHERE hedge_optimisation_run_id=? AND dataset_name=?
                """, (count, digest, source_id, scope, hedge_optimisation_run_id, name))
            try:
                _check_upstream_provenance(connection, ids, requirements, captured)
            except _UpstreamFailure as error:
                raise _Failure("input_provenance", str(error)) from error
            passed.add("input_provenance")
            data = _source_data(connection, base, parametric_run_id, universe, mandate)
            passed.update(("population_coverage", "physical_quantities", "direct_eligibility", "market_data_units",
                           "scenario_completeness", "baseline_reconciliation", "sensitivity_reconciliation"))
            connection.execute("""
                UPDATE hedge_optimisation_run_summary SET coverage_status=?, coverage_label=?
                WHERE hedge_optimisation_run_id=?
            """, (data["coverage"]["coverage_status"], data["label"], hedge_optimisation_run_id))
            metadata = _solver_metadata()
            connection.execute("""
                UPDATE hedge_optimisation_solver_run SET solver_status='RUNNING', package_version=?, highs_version=?,
                  python_version=?, platform=?, architecture=?, binary_fingerprint=?, options_json=?, evidence='Started'
                WHERE hedge_optimisation_run_id=?
            """, (*metadata, hedge_optimisation_run_id))
            solver = _Solver(data["eligible"], data["pre_chf"], data["hedge_chf"], data["fx"], mandate)
            passed.add("constraint_validity")
            solution, _, _, _ = solver.solve()
            passed.update(("solver_status", "objective_constraint_reconciliation"))
            _require(captured == _capture(connection, ids, base, sources), "input_provenance", "Source changed during optimisation")
            for name, kind, path in (
                ("synthetic_hedge_universe", "universe", synthetic_universe_path),
                ("optimisation_mandate", "mandate", optimisation_mandate_path),
            ):
                try:
                    current = load_hedge_artifact(path, kind)
                except (OSError, ValueError, UnicodeError) as error:
                    raise _Failure("input_provenance", f"Artifact changed or became unreadable: {error}") from error
                _require(current.fingerprint == artifacts[name].fingerprint, "input_provenance", f"Artifact changed: {name}")
            connection.execute("SAVEPOINT stage5j_output")
            try:
                _insert_outputs(connection, hedge_optimisation_run_id, data, solver, solution, mandate)
                passed.update(("post_hedge_reconciliation", "output_reconciliation"))
                connection.execute("RELEASE SAVEPOINT stage5j_output")
            except _Failure:
                connection.execute("ROLLBACK TO SAVEPOINT stage5j_output")
                connection.execute("RELEASE SAVEPOINT stage5j_output")
                raise
            connection.execute("""
                UPDATE hedge_optimisation_solver_run SET solver_status='OPTIMAL', evidence='All solves optimal'
                WHERE hedge_optimisation_run_id=?
            """, (hedge_optimisation_run_id,))
        except _Failure as error:
            failure = error
            connection.execute("INSERT INTO hedge_optimisation_issues VALUES (?, 1, ?, ?)",
                               (hedge_optimisation_run_id, error.control, str(error)))
            connection.execute("""
                UPDATE hedge_optimisation_solver_run SET solver_status='FAILED', evidence=?
                WHERE hedge_optimisation_run_id=? AND solver_status='RUNNING'
            """, (str(error), hedge_optimisation_run_id))
        _record_solver_steps(connection, hedge_optimisation_run_id, solver)
        for name in CONTROL_NAMES:
            status = "FAIL" if failure is not None and failure.control == name else ("PASS" if name in passed else "NOT_EVALUATED")
            evidence = str(failure) if status == "FAIL" else ("Reconciled" if status == "PASS" else "Not evaluated")
            connection.execute("""
                UPDATE hedge_optimisation_controls SET status=?, evidence=?
                WHERE hedge_optimisation_run_id=? AND control_name=?
            """, (status, evidence, hedge_optimisation_run_id, name))
        status = "FAILED" if failure else "SUCCESS"
        count = len(data["eligible"]) if data is not None and failure is None else 0
        connection.execute("""
            UPDATE hedge_optimisation_run_summary SET run_status=?, completed_at=?, eligible_count=?,
              position_count=?, universe_count=?, cost_budget_present=? WHERE hedge_optimisation_run_id=?
        """, (status, datetime.now(timezone.utc).isoformat(), count,
              len(data["positions"]) if failure is None and data is not None else 0,
              len(data["instruments"]) if failure is None and data is not None else 0,
              int(mandate["transaction_cost_budget_chf"] is not None) if failure is None else None,
              hedge_optimisation_run_id))
        connection.commit()
        return HedgeOptimisationRunSummary(hedge_optimisation_run_id, status,
                                           data["coverage"]["coverage_status"] if data is not None else None,
                                           count, str(failure) if failure else None)
    except BaseException:
        connection.rollback()
        raise
