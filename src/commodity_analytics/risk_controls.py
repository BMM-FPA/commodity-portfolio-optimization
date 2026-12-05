"""Stage 5B eligibility and input controls for historical risk."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import sqlite3
from typing import Mapping, Sequence

from commodity_analytics.risk_models import (
    HistoricalRiskControlRecord,
    HistoricalRiskInputRecord,
)
from commodity_analytics.stage5c_config import Stage5CConfig


RISK_CONTROL_NAMES = (
    "stage5b_run_eligibility",
    "stage5b_coverage_eligibility",
    "stage5b_input_provenance",
    "scenario_sequence_completeness",
    "aggregation_group_completeness",
    "pnl_numeric_validity",
    "stage5b_reconciliation",
    "var_quantile_reconciliation",
    "es_tail_reconciliation",
    "risk_output_reconciliation",
)

STAGE5B_INPUT_NAMES = (
    "VALUATION_CONTRACT_RESULTS",
    "VALUATION_DELIVERY_RESULTS",
    "STAGE5A_CONTRACT_EXPOSURES",
    "HISTORICAL_FORWARD_CURVES",
    "HISTORICAL_FX_RATES",
)


@dataclass(frozen=True)
class HistoricalRiskInputs:
    valuation_run: Mapping[str, object] | None
    stage5b_summary: Mapping[str, object] | None
    stage5b_reconciliation: Mapping[str, object] | None
    stage5b_provenance: tuple[Mapping[str, object], ...]
    scenarios: tuple[Mapping[str, object], ...]
    aggregations: tuple[Mapping[str, object], ...]
    inputs: tuple[HistoricalRiskInputRecord, ...]
    controls: tuple[HistoricalRiskControlRecord, ...]
    group_keys: tuple[tuple[str, str], ...]
    control_passed: Mapping[str, bool]


def _row_dict(cursor: sqlite3.Cursor, row: tuple[object, ...]) -> dict[str, object]:
    return {
        column[0]: value
        for column, value in zip(cursor.description or (), row, strict=True)
    }


def _fetchall(
    connection: sqlite3.Connection,
    query: str,
    parameters: Sequence[object] = (),
) -> tuple[dict[str, object], ...]:
    cursor = connection.execute(query, parameters)
    return tuple(_row_dict(cursor, row) for row in cursor.fetchall())


def _fetchone(
    connection: sqlite3.Connection,
    query: str,
    parameters: Sequence[object] = (),
) -> dict[str, object] | None:
    rows = _fetchall(connection, query, parameters)
    return rows[0] if len(rows) == 1 else None


def _fingerprint(rows: Sequence[Mapping[str, object]]) -> str:
    def safe_value(value: object) -> object:
        if isinstance(value, float) and not math.isfinite(value):
            return repr(value)
        if isinstance(value, Mapping):
            return {str(key): safe_value(item) for key, item in value.items()}
        if isinstance(value, (tuple, list)):
            return [safe_value(item) for item in value]
        return value

    encoded = json.dumps(
        safe_value(rows),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _control(
    run_id: str,
    name: str,
    passed: bool,
    expected: object,
    observed: object,
    checked_at: str,
    failure: str,
) -> HistoricalRiskControlRecord:
    return {
        "run_id": run_id,
        "control_name": name,
        "dataset_name": (
            "STAGE5B_RUN"
            if name in (
                "stage5b_run_eligibility",
                "stage5b_coverage_eligibility",
                "stage5b_reconciliation",
            )
            else "STAGE5B_SCENARIOS"
            if name in (
                "scenario_sequence_completeness",
                "aggregation_group_completeness",
                "pnl_numeric_validity",
            )
            else "HISTORICAL_RISK"
        ),
        "severity": "BLOCKING",
        "expected_value": str(expected),
        "observed_value": str(observed),
        "status": "PASS" if passed else "FAIL",
        "exception_message": None if passed else failure,
        "checked_at": checked_at,
    }


def collect_historical_risk_inputs(
    connection: sqlite3.Connection,
    run_id: str,
    config: Stage5CConfig,
    checked_at: datetime | None = None,
) -> HistoricalRiskInputs:
    """Load Stage 5B artifacts and evaluate input eligibility and completeness."""
    timestamp = checked_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    checked_at_text = timestamp.isoformat()

    summary = _fetchone(
        connection,
        """
        SELECT *
        FROM pnl_run_summary
        WHERE run_id = ?
        """,
        (run_id,),
    )
    if summary is None:
        raise ValueError(f"No Stage 5B P&L summary exists for run_id {run_id}")

    valuation_run = _fetchone(
        connection,
        """
        SELECT
            valuation_runs.run_id,
            valuation_runs.portfolio_id,
            valuation_runs.valuation_date,
            valuation_runs.reporting_currency,
            run_manifest.stage AS manifest_stage,
            run_manifest.configuration_version AS manifest_configuration_version,
            run_manifest.run_status
        FROM valuation_runs
        JOIN run_manifest USING (run_id)
        WHERE valuation_runs.run_id = ?
        """,
        (run_id,),
    )
    reconciliation = _fetchone(
        connection,
        """
        SELECT *
        FROM pnl_run_reconciliation
        WHERE run_id = ?
        """,
        (run_id,),
    )
    provenance = _fetchall(
        connection,
        """
        SELECT *
        FROM pnl_run_inputs
        WHERE run_id = ?
        ORDER BY dataset_name
        """,
        (run_id,),
    )
    scenarios = _fetchall(
        connection,
        """
        SELECT run_id, scenario_index, previous_date, scenario_date,
               is_reconciled
        FROM pnl_scenarios
        WHERE run_id = ?
        ORDER BY scenario_index
        """,
        (run_id,),
    )
    aggregations = _fetchall(
        connection,
        """
        SELECT run_id, scenario_index, aggregation_level, aggregation_key,
               commodity, contract_count, valued_contract_count,
               excluded_contract_count, unsupported_contract_count,
               blocked_contract_count, pnl_eur, pnl_chf
        FROM pnl_aggregations
        WHERE run_id = ?
        ORDER BY scenario_index, aggregation_level, aggregation_key
        """,
        (run_id,),
    )

    expected_dates = {
        "start_date": config.historical_start_date.isoformat(),
        "end_date": config.historical_end_date.isoformat(),
    }
    stage5b_identity_ok = (
        valuation_run is not None
        and valuation_run.get("run_id") == run_id
        and valuation_run.get("portfolio_id") == config.portfolio_id
        and valuation_run.get("valuation_date") == config.valuation_date.isoformat()
        and valuation_run.get("reporting_currency") == config.reporting_currency
        and valuation_run.get("manifest_stage") == "4.2"
        and valuation_run.get("manifest_configuration_version") == "stage4-2.0"
        and valuation_run.get("run_status") == "SUCCESS"
        and summary.get("policy_version") == "stage5b-1.0"
        and summary.get("historical_start_date") == expected_dates["start_date"]
        and summary.get("historical_end_date") == expected_dates["end_date"]
    )
    coverage_ok = (
        summary.get("coverage_status") in ("FULL", "PARTIAL")
        and summary.get("blocked_contract_count") == 0
        and summary.get("blocking_control_count") == 0
        and summary.get("is_reconciled") == 1
    )
    expected_provenance_names = set(STAGE5B_INPUT_NAMES)
    provenance_names = {str(row.get("dataset_name")) for row in provenance}
    valuation_date_text = config.valuation_date.isoformat()
    expected_provenance_dates = {
        name: (
            (valuation_date_text, valuation_date_text)
            if name in (
                "VALUATION_CONTRACT_RESULTS",
                "VALUATION_DELIVERY_RESULTS",
                "STAGE5A_CONTRACT_EXPOSURES",
            )
            else (expected_dates["start_date"], expected_dates["end_date"])
        )
        for name in STAGE5B_INPUT_NAMES
    }
    provenance_ok = (
        len(provenance) == len(STAGE5B_INPUT_NAMES)
        and provenance_names == expected_provenance_names
        and all(
            row.get("start_date")
            == expected_provenance_dates[str(row.get("dataset_name"))][0]
            and row.get("end_date")
            == expected_provenance_dates[str(row.get("dataset_name"))][1]
            and isinstance(row.get("source_version"), str)
            and bool(str(row["source_version"]).strip())
            and isinstance(row.get("content_fingerprint"), str)
            and len(str(row["content_fingerprint"])) == 64
            and isinstance(row.get("record_count"), int)
            and int(row["record_count"]) >= 0
            for row in provenance
        )
    )

    scenario_indices = [row.get("scenario_index") for row in scenarios]
    scenario_dates_ok = (
        bool(scenarios)
        and scenarios[0].get("previous_date") >= expected_dates["start_date"]
        and scenarios[-1].get("scenario_date") == expected_dates["end_date"]
        and all(
            scenarios[index - 1].get("scenario_date")
            == scenarios[index].get("previous_date")
            for index in range(1, len(scenarios))
        )
        and all(row.get("is_reconciled") == 1 for row in scenarios)
    )
    scenarios_ok = (
        len(scenarios) == config.expected_scenarios
        and scenario_indices == list(range(1, config.expected_scenarios + 1))
        and scenario_dates_ok
    )

    group_keys = tuple(
        sorted(
            {
                (str(row["aggregation_level"]), str(row["aggregation_key"]))
                for row in aggregations
                if row.get("scenario_index") == 1
            }
        )
    )
    expected_levels = set(config.aggregation_levels)
    by_scenario: dict[int, set[tuple[str, str]]] = {}
    duplicate_group = False
    for row in aggregations:
        scenario_index = row.get("scenario_index")
        if not isinstance(scenario_index, int) or isinstance(scenario_index, bool):
            continue
        group_key = (str(row["aggregation_level"]), str(row["aggregation_key"]))
        seen = by_scenario.setdefault(scenario_index, set())
        duplicate_group = duplicate_group or group_key in seen
        seen.add(group_key)
    groups_ok = (
        len(group_keys) == config.expected_aggregation_groups
        and {level for level, _ in group_keys} == expected_levels
        and len(by_scenario) == config.expected_scenarios
        and not duplicate_group
        and all(set(group_keys) == keys for keys in by_scenario.values())
        and all(row.get("contract_count", 0) > 0 for row in aggregations)
    )
    numeric_ok = all(
        isinstance(row.get(field), (int, float))
        and not isinstance(row.get(field), bool)
        and math.isfinite(float(row[field]))
        for row in aggregations
        for field in ("pnl_eur", "pnl_chf")
    )
    reconciliation_ok = (
        reconciliation is not None
        and reconciliation.get("is_reconciled") == 1
        and summary.get("is_reconciled") == 1
        and reconciliation.get("failed_control_count") == 0
        and reconciliation.get("actual_scenario_count")
        == config.expected_scenarios
        and reconciliation.get("actual_aggregation_count")
        == len(aggregations)
    )

    preliminary = {
        "stage5b_run_eligibility": stage5b_identity_ok,
        "stage5b_coverage_eligibility": coverage_ok,
        "stage5b_input_provenance": provenance_ok,
        "scenario_sequence_completeness": scenarios_ok,
        "aggregation_group_completeness": groups_ok,
        "pnl_numeric_validity": numeric_ok,
        "stage5b_reconciliation": reconciliation_ok,
    }

    summary_rows = (summary,)
    stage5b_inputs: tuple[HistoricalRiskInputRecord, ...] = (
        {
            "run_id": run_id,
            "dataset_name": "STAGE5B_RUN_SUMMARY",
            "start_date": expected_dates["start_date"],
            "end_date": expected_dates["end_date"],
            "source_version": str(summary.get("policy_version", "MISSING")),
            "record_count": 1,
            "content_fingerprint": _fingerprint(summary_rows),
        },
        {
            "run_id": run_id,
            "dataset_name": "STAGE5B_SCENARIO_AGGREGATIONS",
            "start_date": expected_dates["start_date"],
            "end_date": expected_dates["end_date"],
            "source_version": str(summary.get("policy_version", "MISSING")),
            "record_count": len(aggregations),
            "content_fingerprint": _fingerprint(aggregations),
        },
    )

    observed_values: Mapping[str, object] = {
        "stage5b_run_eligibility": valuation_run,
        "stage5b_coverage_eligibility": (
            summary.get("coverage_status"),
            summary.get("blocking_control_count"),
            summary.get("is_reconciled"),
        ),
        "stage5b_input_provenance": (
            len(provenance),
            tuple(sorted(provenance_names)),
        ),
        "scenario_sequence_completeness": (
            len(scenarios),
            scenario_indices[:1],
            scenario_indices[-1:],
        ),
        "aggregation_group_completeness": (
            len(group_keys),
            len(aggregations),
            len(by_scenario),
        ),
        "pnl_numeric_validity": f"{len(aggregations)} aggregation rows checked",
        "stage5b_reconciliation": reconciliation,
    }
    expected_values: Mapping[str, object] = {
        "stage5b_run_eligibility": "matching successful Stage 5B source run",
        "stage5b_coverage_eligibility": "FULL or PARTIAL, reconciled, no blocking failures",
        "stage5b_input_provenance": "five valid Stage 5B source fingerprints",
        "scenario_sequence_completeness": (
            f"{config.expected_scenarios} consecutive, reconciled scenarios"
        ),
        "aggregation_group_completeness": (
            f"{config.expected_aggregation_groups} complete groups per scenario"
        ),
        "pnl_numeric_validity": "finite EUR and CHF P&L for every group/scenario",
        "stage5b_reconciliation": "Stage 5B summary and reconciliation view pass",
    }
    failure_messages = {
        "stage5b_run_eligibility": "Stage 5B run identity, status, or policy is invalid",
        "stage5b_coverage_eligibility": "Stage 5B coverage is failed, blocked, or unreconciled",
        "stage5b_input_provenance": "Stage 5B provenance is incomplete or invalid",
        "scenario_sequence_completeness": "Stage 5B scenario sequence is incomplete",
        "aggregation_group_completeness": "Aggregation groups differ or are incomplete",
        "pnl_numeric_validity": "Stage 5B aggregation contains missing or non-finite P&L",
        "stage5b_reconciliation": "Stage 5B reconciliation failed",
    }
    controls: list[HistoricalRiskControlRecord] = [
        _control(
            run_id,
            name,
            preliminary[name],
            expected_values[name],
            observed_values[name],
            checked_at_text,
            failure_messages[name],
        )
        for name in RISK_CONTROL_NAMES[:7]
    ]
    for name in RISK_CONTROL_NAMES[7:]:
        passed = all(preliminary.values())
        controls.append(
            _control(
                run_id,
                name,
                passed,
                "risk calculations and persisted output reconcile",
                "pending metric calculation" if passed else "not run: Stage 5B preflight failed",
                checked_at_text,
                "Risk calculation was not eligible or did not reconcile",
            )
        )

    return HistoricalRiskInputs(
        valuation_run=valuation_run,
        stage5b_summary=summary,
        stage5b_reconciliation=reconciliation,
        stage5b_provenance=provenance,
        scenarios=scenarios,
        aggregations=aggregations,
        inputs=stage5b_inputs,
        controls=tuple(controls),
        group_keys=group_keys,
        control_passed=preliminary,
    )


def finalize_risk_controls(
    controls: Sequence[HistoricalRiskControlRecord],
    *,
    var_passed: bool,
    es_passed: bool,
    output_passed: bool,
    checked_at: str,
) -> tuple[HistoricalRiskControlRecord, ...]:
    """Set calculation control outcomes after risk metrics are computed."""
    passed_by_name = {
        "var_quantile_reconciliation": var_passed,
        "es_tail_reconciliation": es_passed,
        "risk_output_reconciliation": output_passed,
    }
    observed_by_name = {
        "var_quantile_reconciliation": "nearest-rank quantiles verified",
        "es_tail_reconciliation": "fractional tail weights and means verified",
        "risk_output_reconciliation": "risk rows and summary totals verified",
    }
    finalized: list[HistoricalRiskControlRecord] = []
    for control in controls:
        name = control["control_name"]
        if name not in passed_by_name:
            finalized.append(control)
            continue
        passed = passed_by_name[name]
        finalized.append(
            {
                **control,
                "observed_value": observed_by_name[name],
                "status": "PASS" if passed else "FAIL",
                "exception_message": (
                    None if passed else f"{name} failed risk output verification"
                ),
                "checked_at": checked_at,
            }
        )
    return tuple(finalized)
