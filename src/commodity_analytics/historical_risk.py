"""Historical empirical VaR and Expected Shortfall from Stage 5B P&L."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import math
import sqlite3
from typing import Sequence

from commodity_analytics.risk_controls import (
    RISK_CONTROL_NAMES,
    HistoricalRiskInputs,
    collect_historical_risk_inputs,
    finalize_risk_controls,
)
from commodity_analytics.risk_models import (
    AggregationLevel,
    CoverageStatus,
    Currency,
    HistoricalRiskControlRecord,
    HistoricalRiskGroupCoverage,
    HistoricalRiskInputRecord,
    HistoricalRiskResult,
    HistoricalRiskRunSummary,
)
from commodity_analytics.stage5c_config import Stage5CConfig


def calculate_var_es(
    pnl_observations: Sequence[float],
    confidence_level: float,
) -> tuple[float, float, float, float, float]:
    """Return VaR loss, ES loss, boundary P&L, tail-mean P&L, and tail mass."""
    if not pnl_observations:
        raise ValueError("Historical risk requires at least one P&L observation")
    if not 0 < confidence_level < 1:
        raise ValueError("confidence_level must be strictly between zero and one")
    if any(not math.isfinite(value) for value in pnl_observations):
        raise ValueError("Historical P&L observations must be finite")

    losses = sorted(-value for value in pnl_observations)
    count = len(losses)
    rank = math.ceil(confidence_level * count)
    var_loss = losses[rank - 1]

    tail_mass = (1.0 - confidence_level) * count
    mass_remaining = tail_mass
    weighted_tail_loss = 0.0
    for loss in reversed(losses):
        weight = min(1.0, mass_remaining)
        if weight <= 0:
            break
        weighted_tail_loss += loss * weight
        mass_remaining -= weight
    if mass_remaining > 1e-10:
        raise ValueError("Could not fill the configured Expected Shortfall tail")

    es_loss = weighted_tail_loss / tail_mass
    return var_loss, es_loss, -var_loss, -es_loss, tail_mass


_AGGREGATION_LEVELS: dict[str, AggregationLevel] = {
    "PORTFOLIO": "PORTFOLIO",
    "BOOK": "BOOK",
    "COMMODITY": "COMMODITY",
    "MARKET": "MARKET",
    "DIRECTION": "DIRECTION",
    "CONTRACT_STATUS": "CONTRACT_STATUS",
}
_CURRENCIES: dict[str, Currency] = {"EUR": "EUR", "CHF": "CHF"}


def _aggregation_level(value: str) -> AggregationLevel:
    try:
        return _AGGREGATION_LEVELS[value]
    except KeyError as error:
        raise ValueError(f"Unsupported Stage 5B aggregation level {value!r}") from error


def _currency(value: str) -> Currency:
    try:
        return _CURRENCIES[value]
    except KeyError as error:
        raise ValueError(f"Unsupported Stage 5C currency {value!r}") from error


def _insert_inputs(
    connection: sqlite3.Connection,
    inputs: Sequence[HistoricalRiskInputRecord],
) -> None:
    connection.executemany(
        """
        INSERT INTO historical_risk_inputs (
            run_id, dataset_name, start_date, end_date, source_version,
            record_count, content_fingerprint
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row["run_id"],
                row["dataset_name"],
                row["start_date"],
                row["end_date"],
                row["source_version"],
                row["record_count"],
                row["content_fingerprint"],
            )
            for row in inputs
        ],
    )


def _insert_controls(
    connection: sqlite3.Connection,
    controls: Sequence[HistoricalRiskControlRecord],
) -> None:
    connection.executemany(
        """
        INSERT INTO historical_risk_control_results (
            run_id, control_name, dataset_name, severity, expected_value,
            observed_value, status, exception_message, checked_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row["run_id"],
                row["control_name"],
                row["dataset_name"],
                row["severity"],
                row["expected_value"],
                row["observed_value"],
                row["status"],
                row["exception_message"],
                row["checked_at"],
            )
            for row in controls
        ],
    )


def _insert_results(
    connection: sqlite3.Connection,
    results: Sequence[HistoricalRiskResult],
    tolerance: float,
) -> None:
    connection.executemany(
        """
        INSERT INTO historical_var_es (
            run_id, aggregation_level, aggregation_key, currency,
            confidence_level, observation_count, tail_observation_mass,
            value_at_risk_loss, expected_shortfall_loss, var_boundary_pnl,
            es_tail_mean_pnl, reconciliation_tolerance
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row.run_id,
                row.aggregation_level,
                row.aggregation_key,
                row.currency,
                row.confidence_level,
                row.observation_count,
                row.tail_observation_mass,
                row.value_at_risk_loss,
                row.expected_shortfall_loss,
                row.var_boundary_pnl,
                row.es_tail_mean_pnl,
                tolerance,
            )
            for row in results
        ],
    )


def _insert_group_coverage(
    connection: sqlite3.Connection,
    coverage: Sequence[HistoricalRiskGroupCoverage],
    policy_version: str,
) -> None:
    connection.executemany(
        """
        INSERT INTO historical_risk_group_coverage (
            run_id, aggregation_level, aggregation_key, coverage_status,
            coverage_policy_version, member_contract_count,
            active_risk_bearing_count, valued_active_count,
            unsupported_active_count, blocked_active_count,
            excluded_inactive_count, out_of_scope_valued_count
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row.run_id,
                row.aggregation_level,
                row.aggregation_key,
                row.coverage_status,
                policy_version,
                row.member_contract_count,
                row.active_risk_bearing_count,
                row.valued_active_count,
                row.unsupported_active_count,
                row.blocked_active_count,
                row.excluded_inactive_count,
                row.out_of_scope_valued_count,
            )
            for row in coverage
        ],
    )


def _insert_summary(
    connection: sqlite3.Connection,
    summary: HistoricalRiskRunSummary,
    config: Stage5CConfig,
    completed_at: str,
) -> None:
    connection.execute(
        """
        INSERT INTO historical_risk_run_summary (
            run_id, coverage_status, policy_version, completed_at,
            historical_start_date, historical_end_date, scenario_count,
            aggregation_group_count, result_count, input_count, control_count,
            blocking_control_count, reconciliation_tolerance, is_reconciled
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            summary.run_id,
            summary.coverage_status,
            config.configuration_version,
            completed_at,
            config.historical_start_date.isoformat(),
            config.historical_end_date.isoformat(),
            summary.scenario_count,
            summary.aggregation_group_count,
            summary.result_count,
            summary.input_count,
            summary.control_count,
            summary.blocking_control_count,
            config.reconciliation_tolerance,
            int(summary.is_reconciled),
        ),
    )


def _make_results(
    run_id: str,
    inputs: HistoricalRiskInputs,
    config: Stage5CConfig,
) -> tuple[HistoricalRiskResult, ...]:
    pnl_by_group_currency: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    for row in inputs.aggregations:
        group = (
            str(row["aggregation_level"]),
            str(row["aggregation_key"]),
        )
        pnl_by_group_currency[(group[0], group[1], "EUR")].append(
            float(row["pnl_eur"])
        )
        pnl_by_group_currency[(group[0], group[1], "CHF")].append(
            float(row["pnl_chf"])
        )

    results: list[HistoricalRiskResult] = []
    for aggregation_level, aggregation_key in inputs.group_keys:
        for currency in config.currencies:
            observations = pnl_by_group_currency[
                (aggregation_level, aggregation_key, currency)
            ]
            for confidence_level in config.confidence_levels:
                (
                    var_loss,
                    es_loss,
                    boundary_pnl,
                    tail_mean_pnl,
                    tail_mass,
                ) = calculate_var_es(observations, confidence_level)
                results.append(
                    HistoricalRiskResult(
                        run_id=run_id,
                        aggregation_level=_aggregation_level(aggregation_level),
                        aggregation_key=aggregation_key,
                        currency=_currency(currency),
                        confidence_level=confidence_level,
                        observation_count=len(observations),
                        tail_observation_mass=tail_mass,
                        value_at_risk_loss=var_loss,
                        expected_shortfall_loss=es_loss,
                        var_boundary_pnl=boundary_pnl,
                        es_tail_mean_pnl=tail_mean_pnl,
                    )
                )
    return tuple(results)


def _validate_results(
    results: Sequence[HistoricalRiskResult],
    inputs: HistoricalRiskInputs,
    config: Stage5CConfig,
) -> tuple[bool, bool, bool]:
    expected_count = (
        len(inputs.group_keys)
        * len(config.currencies)
        * len(config.confidence_levels)
    )
    output_ok = len(results) == expected_count and expected_count > 0
    var_ok = True
    es_ok = True
    expected_scenarios = config.expected_scenarios
    result_keys: set[tuple[str, str, str, float]] = set()

    pnl_lookup: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    for row in inputs.aggregations:
        pnl_lookup[
            (str(row["aggregation_level"]), str(row["aggregation_key"]), "EUR")
        ].append(float(row["pnl_eur"]))
        pnl_lookup[
            (str(row["aggregation_level"]), str(row["aggregation_key"]), "CHF")
        ].append(float(row["pnl_chf"]))

    for result in results:
        key = (
            result.aggregation_level,
            result.aggregation_key,
            result.currency,
            result.confidence_level,
        )
        if key in result_keys:
            output_ok = False
        result_keys.add(key)
        output_ok = output_ok and (
            result.observation_count == expected_scenarios
            and math.isfinite(result.value_at_risk_loss)
            and math.isfinite(result.expected_shortfall_loss)
            and result.expected_shortfall_loss
            + config.reconciliation_tolerance
            >= result.value_at_risk_loss
        )
        observations = pnl_lookup[
            (
                result.aggregation_level,
                result.aggregation_key,
                result.currency,
            )
        ]
        losses = sorted(-value for value in observations)
        rank = math.ceil(result.confidence_level * len(losses))
        var_ok = var_ok and (
            len(observations) == expected_scenarios
            and abs(result.value_at_risk_loss - losses[rank - 1])
            <= config.reconciliation_tolerance
            and abs(result.var_boundary_pnl + result.value_at_risk_loss)
            <= config.reconciliation_tolerance
        )
        expected = calculate_var_es(observations, result.confidence_level)
        es_ok = es_ok and (
            abs(result.expected_shortfall_loss - expected[1])
            <= config.reconciliation_tolerance
            and abs(result.tail_observation_mass - expected[4])
            <= config.reconciliation_tolerance
            and abs(result.es_tail_mean_pnl + result.expected_shortfall_loss)
            <= config.reconciliation_tolerance
        )
    expected_keys = {
        (level, key, currency, confidence)
        for level, key in inputs.group_keys
        for currency in config.currencies
        for confidence in config.confidence_levels
    }
    output_ok = output_ok and result_keys == expected_keys
    by_group_currency: dict[tuple[str, str, str], list[HistoricalRiskResult]] = defaultdict(list)
    for result in results:
        by_group_currency[
            (
                result.aggregation_level,
                result.aggregation_key,
                result.currency,
            )
        ].append(result)
    for group_results in by_group_currency.values():
        ordered = sorted(group_results, key=lambda row: row.confidence_level)
        output_ok = output_ok and all(
            higher.value_at_risk_loss + config.reconciliation_tolerance
            >= lower.value_at_risk_loss
            and higher.expected_shortfall_loss
            + config.reconciliation_tolerance
            >= lower.expected_shortfall_loss
            for lower, higher in zip(ordered, ordered[1:], strict=False)
        )
    return var_ok, es_ok, output_ok


def _summary(
    run_id: str,
    coverage_status: CoverageStatus,
    scenario_count: int,
    group_count: int,
    result_count: int,
    blocking_control_count: int,
) -> HistoricalRiskRunSummary:
    return HistoricalRiskRunSummary(
        run_id=run_id,
        coverage_status=coverage_status,
        scenario_count=scenario_count,
        aggregation_group_count=group_count,
        result_count=result_count,
        input_count=2,
        control_count=len(RISK_CONTROL_NAMES),
        blocking_control_count=blocking_control_count,
        is_reconciled=(
            coverage_status in ("FULL", "PARTIAL")
            and blocking_control_count == 0
        ),
    )


def run_historical_risk(
    connection: sqlite3.Connection,
    run_id: str,
    config: Stage5CConfig,
    completed_at: datetime | None = None,
) -> HistoricalRiskRunSummary:
    """Calculate and persist historical VaR/ES from a Stage 5B replay run."""
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id must be a non-empty string")
    if (
        config.stage != "5C"
        or config.configuration_version != "stage5c-1.0"
        or config.var_method != "EMPIRICAL_NEAREST_RANK"
        or config.es_method != "EXACT_FRACTIONAL_TAIL_MEAN"
        or config.loss_sign_convention != "LOSS_POSITIVE"
        or config.coverage_policy_version != "stage5c-coverage-1.0"
    ):
        raise ValueError("Unsupported or inconsistent Stage 5C risk policy")

    timestamp = completed_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    timestamp_text = timestamp.isoformat()

    existing = connection.execute(
        """
        SELECT
            EXISTS (
                SELECT 1 FROM historical_risk_run_summary WHERE run_id = ?
            )
            OR EXISTS (
                SELECT 1 FROM historical_risk_inputs WHERE run_id = ?
            )
            OR EXISTS (
                SELECT 1 FROM historical_var_es WHERE run_id = ?
            )
            OR EXISTS (
                SELECT 1
                FROM historical_risk_control_results
                WHERE run_id = ?
            )
            OR EXISTS (
                SELECT 1
                FROM historical_risk_group_coverage
                WHERE run_id = ?
            )
        """,
        (run_id, run_id, run_id, run_id, run_id),
    ).fetchone()
    if existing is not None and existing[0]:
        raise ValueError(f"Historical risk outputs already exist for run_id {run_id}")

    inputs = collect_historical_risk_inputs(
        connection,
        run_id,
        config,
        completed_at,
    )
    preflight_passed = all(
        inputs.control_passed.values()
    )
    results = _make_results(run_id, inputs, config) if preflight_passed else ()
    if preflight_passed:
        var_passed, es_passed, output_passed = _validate_results(
            results,
            inputs,
            config,
        )
        output_passed = output_passed and inputs.group_coverage_reconciles
    else:
        var_passed = es_passed = output_passed = False

    controls = finalize_risk_controls(
        inputs.controls,
        var_passed=var_passed,
        es_passed=es_passed,
        output_passed=output_passed,
        checked_at=timestamp_text,
    )
    blocking_count = sum(control["status"] == "FAIL" for control in controls)
    risk_success = preflight_passed and blocking_count == 0

    if not risk_success and results:
        results = ()
    if not risk_success or inputs.stage5b_summary is None:
        coverage_status: CoverageStatus = "FAILED"
    elif inputs.stage5b_summary["coverage_status"] == "PARTIAL":
        coverage_status = "PARTIAL"
    else:
        coverage_status = "FULL"
    scenario_count = len(inputs.scenarios)
    group_count = len(inputs.group_keys) if risk_success else 0
    summary = _summary(
        run_id,
        coverage_status,
        scenario_count,
        group_count,
        len(results),
        blocking_count,
    )

    connection.execute("SAVEPOINT stage5c_historical_risk")
    try:
        _insert_inputs(connection, inputs.inputs)
        _insert_results(connection, results, config.reconciliation_tolerance)
        _insert_controls(connection, controls)
        _insert_summary(connection, summary, config, timestamp_text)
        _insert_group_coverage(
            connection,
            inputs.group_coverage,
            config.coverage_policy_version,
        )
        reconciliation = connection.execute(
            """
            SELECT is_reconciled
            FROM historical_risk_run_reconciliation
            WHERE run_id = ?
            """,
            (run_id,),
        ).fetchone()
        coverage_reconciliation = connection.execute(
            """
            SELECT is_reconciled
            FROM historical_risk_group_coverage_reconciliation
            WHERE run_id = ?
            """,
            (run_id,),
        ).fetchone()
        if (
            reconciliation is None
            or reconciliation[0] != 1
            or coverage_reconciliation is None
            or coverage_reconciliation[0] != 1
        ):
            raise ValueError("Persisted historical risk outputs do not reconcile")
        connection.execute("RELEASE SAVEPOINT stage5c_historical_risk")
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT stage5c_historical_risk")
        connection.execute("RELEASE SAVEPOINT stage5c_historical_risk")
        raise

    return summary
