"""Coverage-aware Stage 5H historical replay P&L attribution."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import sqlite3
from typing import Sequence

from commodity_analytics.historical_replay_pnl_attribution_controls import (
    BLOCKING_CONTROLS,
    CONTROL_EXPECTATIONS,
    EXPECTED_COUNTS,
    INPUT_DATASETS,
    REQUIRED_SOURCE_DATASETS,
)
from commodity_analytics.historical_replay_pnl_attribution_models import (
    HistoricalReplayAttributionRunSummary,
)
from commodity_analytics.parametric_controls import (
    DATASETS,
    MARKET_DATASETS,
    ControlFailure,
    fingerprint,
    source_rows,
)
from commodity_analytics.stage5h_historical_replay_attribution_config import (
    MARKETS,
    Stage5HConfig,
)
from commodity_analytics.volatility_controls import PARAMETRIC_DATASETS

CONTROL_TABLE = "historical_replay_pnl_attribution_control_results"
INPUT_TABLE = "historical_replay_pnl_attribution_inputs"
COVERAGE_TABLE = "historical_replay_pnl_attribution_group_coverage"
FACTOR_TABLE = "historical_replay_pnl_attribution_factor_contributions"
COMPONENT_TABLE = "historical_replay_pnl_attribution_group_components"
AGGREGATION_TABLE = "historical_replay_pnl_attribution_aggregation_reconciliation"
INVESTIGATION_TABLE = "historical_replay_pnl_attribution_residual_investigations"
SUMMARY_TABLE = "historical_replay_pnl_attribution_run_summary"

GROUP_LEVELS = (
    "PORTFOLIO", "BOOK", "COMMODITY", "MARKET", "DIRECTION", "CONTRACT_STATUS",
)
DIMENSION_LEVELS = ("BOOK", "COMMODITY", "MARKET", "DIRECTION", "CONTRACT_STATUS")
EXPOSURE_GROUP_COLUMNS = {
    "PORTFOLIO": "portfolio_id",
    "BOOK": "book_id",
    "COMMODITY": "commodity",
    "MARKET": "market_id",
    "DIRECTION": "direction",
    "CONTRACT_STATUS": "contract_status",
}


class ResidualControlFailure(ControlFailure):
    """Residual failure retaining exact per-key investigation evidence."""

    def __init__(self, message: str, investigations: Sequence[tuple[object, ...]]):
        super().__init__("residual_tolerance_and_investigation", message)
        self.investigations = tuple(investigations)


def _rows(
    connection: sqlite3.Connection,
    query: str,
    parameters: Sequence[object] = (),
) -> tuple[dict[str, object], ...]:
    cursor = connection.execute(query, parameters)
    names = [item[0] for item in cursor.description or ()]
    return tuple(dict(zip(names, row, strict=True)) for row in cursor)


def _one(
    connection: sqlite3.Connection,
    query: str,
    parameters: Sequence[object] = (),
) -> dict[str, object] | None:
    rows = _rows(connection, query, parameters)
    return rows[0] if len(rows) == 1 else None


def _finite(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _close(left: float, right: float, config: Stage5HConfig) -> bool:
    return (
        math.isfinite(left) and math.isfinite(right)
        and abs(left - right) <= config.absolute_tolerance
        + config.relative_tolerance * max(abs(left), abs(right))
    )


def _source_id(dataset: str, ids: tuple[str, str, str, str]) -> str:
    valuation, exposure, replay, historical = ids
    if dataset.startswith("historical_risk"):
        return historical
    if dataset.startswith("pnl_") or dataset == "contract_pnl_results":
        return replay
    if dataset.startswith("exposure_") or dataset == "contract_exposures":
        return exposure
    return valuation


def _table_fingerprint(
    connection: sqlite3.Connection,
    table: str,
    run_column: str,
    run_id: str,
) -> tuple[int, str]:
    columns = connection.execute(f"PRAGMA table_info({table})").fetchall()
    primary_key = [row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]]
    if not primary_key:
        raise ValueError(f"Dataset {table} has no primary key")
    rows = connection.execute(
        f"SELECT * FROM {table} WHERE {run_column} = ? ORDER BY {', '.join(primary_key)}",
        (run_id,),
    )
    return fingerprint(iter(rows))


def _collect_inputs(
    connection: sqlite3.Connection,
    source: dict[str, object] | None,
    parametric_run_id: str,
    config: Stage5HConfig,
) -> dict[str, dict[str, object]]:
    source_ids = (
        tuple(str(source[name]) for name in (
            "valuation_run_id", "exposure_run_id", "replay_run_id", "historical_risk_run_id",
        ))
        if source is not None and all(source[name] is not None for name in (
            "valuation_run_id", "exposure_run_id", "replay_run_id", "historical_risk_run_id",
        ))
        else None
    )
    start = config.stage5d.stage5c.historical_start_date.isoformat()
    end = config.stage5d.stage5c.historical_end_date.isoformat()
    portfolio = config.stage5d.stage5c.portfolio_id
    captured: dict[str, dict[str, object]] = {}

    def record(
        name: str,
        source_run_id: str | None,
        scope: str,
        result: tuple[int, str] | None,
        *,
        reason: str | None = None,
        missing: bool = False,
    ) -> None:
        if result is None:
            status = "MISSING" if missing else "NOT_EVALUATED"
            count, digest = None, None
            status_reason = reason or "Required source dataset was not evaluated"
        elif result[0] == 0 and (
            name in REQUIRED_SOURCE_DATASETS or name in PARAMETRIC_DATASETS
        ):
            status, count, digest = "MISSING", None, None
            status_reason = reason or "Required source dataset has no rows"
        else:
            status, count, digest, status_reason = "PRESENT", result[0], result[1], None
        captured[name] = {
            "dataset_name": name,
            "source_run_id": source_run_id,
            "selection_scope": scope,
            "record_count": count,
            "content_fingerprint": digest,
            "presence_status": status,
            "status_reason": status_reason,
        }

    for dataset in DATASETS:
        if source_ids is None:
            record(dataset, None, "Stage 5D lineage unavailable", None)
            continue
        upstream_id = _source_id(dataset, source_ids)
        if dataset == "contracts":
            scope = f"portfolio_id={portfolio}"
        elif dataset in MARKET_DATASETS:
            scope = f"window={start}..{end}" if dataset != "markets" else "all markets"
        else:
            scope = f"run_id={upstream_id}"
        recorded_id = None if dataset == "contracts" or dataset in MARKET_DATASETS else upstream_id
        try:
            result = fingerprint(source_rows(
                connection, dataset, upstream_id, start, end, portfolio,
            ))
        except (sqlite3.OperationalError, ValueError) as error:
            record(
                dataset, recorded_id, scope, None,
                reason=f"Source query unavailable: {error}", missing=True,
            )
            continue
        record(dataset, recorded_id, scope, result)

    for dataset in PARAMETRIC_DATASETS:
        if source is None:
            record(dataset, parametric_run_id, "Stage 5D run unavailable", None)
            continue
        try:
            result = _table_fingerprint(
                connection, dataset, "parametric_run_id", parametric_run_id,
            )
        except (sqlite3.OperationalError, ValueError) as error:
            record(
                dataset, parametric_run_id, f"parametric_run_id={parametric_run_id}",
                None, reason=f"Stage 5D dataset unavailable: {error}", missing=True,
            )
            continue
        record(dataset, parametric_run_id, f"parametric_run_id={parametric_run_id}", result)

    if tuple(captured) != INPUT_DATASETS or len(captured) != 36:
        raise ValueError(f"Expected 36 Stage 5H source datasets, found {len(captured)}")
    return captured


def _persist_inputs(
    connection: sqlite3.Connection,
    attribution_run_id: str,
    captured: dict[str, dict[str, object]],
) -> None:
    connection.executemany(
        f"INSERT INTO {INPUT_TABLE} VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                attribution_run_id, name, row["source_run_id"], row["selection_scope"],
                "stage5h-input-v1", row["record_count"], row["content_fingerprint"],
                row["presence_status"], row["status_reason"],
            )
            for name, row in captured.items()
        ],
    )


def _same_fingerprints(
    left: dict[str, dict[str, object]],
    right: dict[str, dict[str, object]],
) -> bool:
    return all(
        left[name]["presence_status"] == right[name]["presence_status"]
        and left[name]["record_count"] == right[name]["record_count"]
        and left[name]["content_fingerprint"] == right[name]["content_fingerprint"]
        for name in INPUT_DATASETS
    )


def _validate_input_provenance(
    connection: sqlite3.Connection,
    parametric_run_id: str,
    captured: dict[str, dict[str, object]],
    passed: set[str],
    observations: dict[str, str],
) -> None:
    try:
        originals = {
            str(row["dataset_name"]): row for row in _rows(
                connection,
                "SELECT * FROM parametric_risk_inputs WHERE parametric_run_id = ?",
                (parametric_run_id,),
            )
        }
    except sqlite3.OperationalError as error:
        raise ControlFailure(
            "input_provenance_integrity", f"Stage 5D provenance is unavailable: {error}",
        ) from error

    for dataset in DATASETS:
        current = captured[dataset]
        original = originals.get(dataset)
        if (
            original is None
            or current["presence_status"] != "PRESENT"
            or original["presence_status"] != "PRESENT"
            or current["record_count"] != original["record_count"]
            or current["content_fingerprint"] != original["content_fingerprint"]
        ):
            raise ControlFailure(
                "input_provenance_integrity",
                f"Current Stage 5D source fingerprint differs for {dataset}",
            )
    missing_outputs = [
        name for name in PARAMETRIC_DATASETS
        if captured[name]["presence_status"] != "PRESENT"
    ]
    if missing_outputs:
        raise ControlFailure(
            "input_provenance_integrity",
            f"Stage 5D output snapshots are missing: {missing_outputs}",
        )
    passed.add("input_provenance_integrity")
    observations["input_provenance_integrity"] = "36 current provenance snapshots are present and match"


def _validate_source(
    connection: sqlite3.Connection,
    source: dict[str, object] | None,
    config: Stage5HConfig,
    passed: set[str],
    observations: dict[str, str],
) -> dict[str, object]:
    if source is None:
        raise ControlFailure("source_run_eligibility", "Stage 5D run is missing")
    lineage = tuple(source[name] for name in (
        "valuation_run_id", "exposure_run_id", "replay_run_id", "historical_risk_run_id",
    ))
    if (
        source["run_status"] != "SUCCESS" or source["is_reconciled"] != 1
        or source["coverage_status"] not in ("FULL", "PARTIAL")
        or source["configuration_hash"] != config.stage5d.configuration_hash
        or any(value is None for value in lineage)
        or len(set(lineage)) != 1
        or source["valuation_date"] != config.stage5d.stage5c.valuation_date.isoformat()
    ):
        raise ControlFailure(
            "source_run_eligibility",
            "Stage 5D must be successful, reconciled, configuration matched, and lineage consistent",
        )
    reconciliation = _one(
        connection,
        "SELECT * FROM parametric_risk_run_reconciliation WHERE parametric_run_id = ?",
        (str(source["parametric_run_id"]),),
    )
    replay = _one(
        connection, "SELECT * FROM pnl_run_summary WHERE run_id = ?", (str(source["replay_run_id"]),),
    )
    historical = _one(
        connection,
        "SELECT * FROM historical_risk_run_summary WHERE run_id = ?",
        (str(source["historical_risk_run_id"]),),
    )
    if (
        reconciliation is None or reconciliation["is_reconciled"] != 1
        or replay is None or replay["coverage_status"] not in ("FULL", "PARTIAL")
        or replay["is_reconciled"] != 1 or replay["scenario_count"] != 782
        or historical is None or historical["coverage_status"] not in ("FULL", "PARTIAL")
        or historical["is_reconciled"] != 1
    ):
        raise ControlFailure(
            "source_run_eligibility", "Stage 5B/5C.1/5D source run reconciliation failed",
        )
    passed.add("source_run_eligibility")
    observations["source_run_eligibility"] = (
        f"Stage 5D={source['parametric_run_id']}, replay={source['replay_run_id']}, "
        f"historical risk={source['historical_risk_run_id']}"
    )
    return source


def _coverage_fields(row: dict[str, object]) -> tuple[object, ...]:
    return tuple(row[name] for name in (
        "aggregation_level", "aggregation_key", "coverage_status", "coverage_policy_version",
        "member_contract_count", "active_risk_bearing_count", "valued_active_count",
        "unsupported_active_count", "blocked_active_count", "excluded_inactive_count",
        "out_of_scope_valued_count",
    ))


def _validate_coverage(
    connection: sqlite3.Connection,
    source: dict[str, object],
    passed: set[str],
    observations: dict[str, str],
) -> tuple[dict[str, object], ...]:
    parametric_id = str(source["parametric_run_id"])
    historical_id = str(source["historical_risk_run_id"])
    stage5d = _rows(
        connection,
        """SELECT * FROM parametric_risk_group_coverage
           WHERE parametric_run_id = ? ORDER BY aggregation_level, aggregation_key""",
        (parametric_id,),
    )
    stage5c = _rows(
        connection,
        """SELECT * FROM historical_risk_group_coverage
           WHERE run_id = ? ORDER BY aggregation_level, aggregation_key""",
        (historical_id,),
    )
    if len(stage5d) != 18 or len(stage5c) != 18:
        raise ControlFailure(
            "source_coverage_reconciliation", "Expected 18 Stage 5C.1 and Stage 5D coverage groups",
        )
    if any(row["coverage_status"] == "BLOCKED" for row in (*stage5d, *stage5c)):
        raise ControlFailure("source_coverage_reconciliation", "Blocked source group cannot be attributed")
    if any(
        _coverage_fields(left) != _coverage_fields(right)
        for left, right in zip(stage5d, stage5c, strict=True)
    ):
        raise ControlFailure("source_coverage_reconciliation", "Stage 5D coverage differs from Stage 5C.1")
    if any(row["aggregation_level"] not in GROUP_LEVELS for row in stage5d):
        raise ControlFailure("source_coverage_reconciliation", "Unexpected aggregation level")
    passed.add("source_coverage_reconciliation")
    observations["source_coverage_reconciliation"] = "18 Stage 5C.1 and Stage 5D groups match"
    return tuple(stage5d)


def _factor_panel(
    connection: sqlite3.Connection,
    source: dict[str, object],
    config: Stage5HConfig,
    passed: set[str],
    observations: dict[str, str],
) -> tuple[dict[str, object], ...]:
    parametric_id = str(source["parametric_run_id"])
    factors = _rows(
        connection,
        """SELECT * FROM parametric_risk_factors
           WHERE parametric_run_id = ? ORDER BY factor_ordinal""",
        (parametric_id,),
    )
    expected_ids = [
        f"{market}:{rank}" for market in MARKETS for rank in range(1, 25)
    ] + ["EUR_CHF"]
    if len(factors) != 97 or [str(row["factor_id"]) for row in factors] != expected_ids:
        raise ControlFailure("factor_identity_reconciliation", "Stage 5D factor IDs/order differ")
    for ordinal, row in enumerate(factors, start=1):
        expected = (
            ordinal, "FX" if ordinal == 97 else "COMMODITY",
            None if ordinal == 97 else MARKETS[(ordinal - 1) // 24],
            None if ordinal == 97 else ((ordinal - 1) % 24) + 1,
        )
        observed = (
            int(row["factor_ordinal"]), str(row["factor_type"]),
            row["market_id"], row["curve_rank"],
        )
        if observed != expected or not _finite(row["base_value"]) or float(row["base_value"]) <= 0:
            raise ControlFailure(
                "factor_identity_reconciliation", f"Invalid factor identity at ordinal {ordinal}",
            )
    passed.add("factor_identity_reconciliation")
    observations["factor_identity_reconciliation"] = "96 ordered market/rank factors followed by EUR_CHF"
    return factors


def _scenario_panel(
    connection: sqlite3.Connection,
    replay_run_id: str,
    factors: Sequence[dict[str, object]],
    passed: set[str],
    observations: dict[str, str],
) -> tuple[dict[str, object], ...]:
    scenarios = _rows(
        connection,
        "SELECT * FROM pnl_scenarios WHERE run_id = ? ORDER BY scenario_index",
        (replay_run_id,),
    )
    commodity_ids = [str(row["factor_id"]) for row in factors[:96]]
    if len(scenarios) != 782:
        raise ControlFailure("scenario_panel_integrity", f"Expected 782 scenarios, found {len(scenarios)}")
    previous_date: str | None = None
    for index, row in enumerate(scenarios, start=1):
        if (
            int(row["scenario_index"]) != index
            or int(row["factor_return_count"]) != 96
            or row["is_reconciled"] != 1
            or (previous_date is not None and str(row["previous_date"]) != previous_date)
            or str(row["previous_date"]) >= str(row["scenario_date"])
            or not _finite(row["fx_return"])
            or float(row["fx_return"]) <= -1.0
        ):
            raise ControlFailure("scenario_panel_integrity", f"Invalid paired scenario {index}")
        try:
            returns = json.loads(str(row["factor_returns_json"]))
        except (TypeError, ValueError) as error:
            raise ControlFailure(
                "scenario_panel_integrity", f"Invalid factor return JSON in scenario {index}",
            ) from error
        if (
            not isinstance(returns, dict)
            or set(returns) != set(commodity_ids)
            or any(not _finite(value) or float(value) <= -1.0 for value in returns.values())
        ):
            raise ControlFailure(
                "scenario_panel_integrity", f"Scenario {index} does not contain 96 finite returns",
            )
        row["factor_returns"] = {factor_id: float(returns[factor_id]) for factor_id in commodity_ids}
        row["fx_return_value"] = float(row["fx_return"])
        previous_date = str(row["scenario_date"])
    passed.add("scenario_panel_integrity")
    observations["scenario_panel_integrity"] = "782 sequential paired scenarios and 97 returns validated"
    return tuple(scenarios)


def _load_sensitivities(
    connection: sqlite3.Connection,
    source: dict[str, object],
    coverage: Sequence[dict[str, object]],
    factors: Sequence[dict[str, object]],
    config: Stage5HConfig,
    passed: set[str],
    observations: dict[str, str],
) -> dict[tuple[str, str], tuple[dict[str, object], ...]]:
    parametric_id = str(source["parametric_run_id"])
    rows = _rows(
        connection,
        """SELECT * FROM parametric_group_sensitivities
           WHERE parametric_run_id = ?
           ORDER BY aggregation_level, aggregation_key, factor_id""",
        (parametric_id,),
    )
    if len(rows) != 18 * 97:
        raise ControlFailure("sensitivity_reconciliation", "Expected 1746 Stage 5D sensitivities")
    coverage_by_key = {
        (str(row["aggregation_level"]), str(row["aggregation_key"])): row for row in coverage
    }
    factors_by_id = {str(row["factor_id"]): row for row in factors}
    grouped: dict[tuple[str, str], dict[str, dict[str, object]]] = {}
    for row in rows:
        key = (str(row["aggregation_level"]), str(row["aggregation_key"]))
        factor_id = str(row["factor_id"])
        bucket = grouped.setdefault(key, {})
        if key not in coverage_by_key or factor_id in bucket or factor_id not in factors_by_id:
            raise ControlFailure("sensitivity_reconciliation", f"Unexpected sensitivity key {key}/{factor_id}")
        bucket[factor_id] = row

    base_fx = float(factors[-1]["base_value"])
    result: dict[tuple[str, str], tuple[dict[str, object], ...]] = {}
    for group in coverage:
        key = (str(group["aggregation_level"]), str(group["aggregation_key"]))
        status = str(group["coverage_status"])
        sensitivity_rows = grouped.get(key, {})
        if len(sensitivity_rows) != 97:
            raise ControlFailure("sensitivity_reconciliation", f"Missing sensitivities for {key}")
        ordered: list[dict[str, object]] = []
        for factor in factors:
            factor_id = str(factor["factor_id"])
            row = sensitivity_rows.get(factor_id)
            if row is None or str(row["coverage_status"]) != status:
                raise ControlFailure("sensitivity_reconciliation", f"Coverage mismatch for {key}/{factor_id}")
            eur, chf = row["coefficient_eur"], row["coefficient_chf"]
            if status == "UNSUPPORTED_ACTIVE":
                if eur is not None or chf is not None or row["signed_mwh"] is not None:
                    raise ControlFailure("sensitivity_reconciliation", f"Unsupported sensitivity is numeric for {key}")
            else:
                if not _finite(eur) or not _finite(chf):
                    raise ControlFailure("sensitivity_reconciliation", f"Missing sensitivity for {key}/{factor_id}")
                eur_value, chf_value = float(eur), float(chf)
                if factor_id == "EUR_CHF":
                    if row["signed_mwh"] is not None or not _close(eur_value, 0.0, config):
                        raise ControlFailure("sensitivity_reconciliation", f"Invalid EUR_CHF sensitivity for {key}")
                else:
                    if not _finite(row["signed_mwh"]):
                        raise ControlFailure("sensitivity_reconciliation", f"Missing signed MWh for {key}/{factor_id}")
                    if (
                        not _close(eur_value, float(row["signed_mwh"]) * float(factor["base_value"]), config)
                        or not _close(chf_value, eur_value * base_fx, config)
                    ):
                        raise ControlFailure("sensitivity_reconciliation", f"Sensitivity formula differs for {key}/{factor_id}")
                if status in ("EXCLUDED_INACTIVE", "NO_ACTIVE_EXPOSURE") and (
                    eur_value != 0.0 or chf_value != 0.0
                    or (factor_id != "EUR_CHF" and float(row["signed_mwh"]) != 0.0)
                ):
                    raise ControlFailure("sensitivity_reconciliation", f"Inactive sensitivity is nonzero for {key}")
            ordered.append(row)
        result[key] = tuple(ordered)

    for level in DIMENSION_LEVELS:
        children = [row for row in coverage if row["aggregation_level"] == level]
        for ordinal, factor in enumerate(factors):
            factor_id = str(factor["factor_id"])
            for coefficient in ("coefficient_eur", "coefficient_chf"):
                parent = grouped[("PORTFOLIO", config.stage5d.stage5c.portfolio_id)][factor_id][coefficient]
                child_values = [
                    grouped[(level, str(row["aggregation_key"]))][factor_id][coefficient]
                    for row in children
                ]
                measured = [float(value) for value in child_values if value is not None]
                if parent is None:
                    if measured:
                        raise ControlFailure("sensitivity_reconciliation", f"Unsupported portfolio has measured {level} sensitivities")
                elif not _close(sum(measured), float(parent), config):
                    raise ControlFailure(
                        "sensitivity_reconciliation",
                        f"{level} factor {ordinal + 1} sensitivities do not reconcile",
                    )
    passed.add("sensitivity_reconciliation")
    observations["sensitivity_reconciliation"] = "All 1746 coverage-aware sensitivities reconcile"
    return result


def _load_authoritative_aggregations(
    connection: sqlite3.Connection,
    replay_run_id: str,
    coverage: Sequence[dict[str, object]],
) -> dict[tuple[int, str, str], dict[str, object]]:
    source_rows_by_key = _rows(
        connection,
        """SELECT * FROM pnl_aggregations WHERE run_id = ?
           ORDER BY scenario_index, aggregation_level, aggregation_key""",
        (replay_run_id,),
    )
    if len(source_rows_by_key) != 782 * 18:
        raise ControlFailure("scenario_panel_integrity", "Expected 14076 Stage 5B aggregation rows")
    groups = {
        (str(row["aggregation_level"]), str(row["aggregation_key"])): row for row in coverage
    }
    if len(groups) != 18:
        raise ControlFailure("source_coverage_reconciliation", "Stage 5C.1 group keys are not unique")
    result: dict[tuple[int, str, str], dict[str, object]] = {}
    for row in source_rows_by_key:
        key = (int(row["scenario_index"]), str(row["aggregation_level"]), str(row["aggregation_key"]))
        group = groups.get((key[1], key[2]))
        if group is None or key in result:
            raise ControlFailure("scenario_panel_integrity", f"Stage 5B aggregation has an unknown key {key}")
        if not _finite(row["pnl_eur"]) or not _finite(row["pnl_chf"]):
            raise ControlFailure("scenario_panel_integrity", f"Stage 5B authoritative P&L is invalid for {key}")
        if (
            int(row["contract_count"]) != int(group["member_contract_count"])
            or int(row["valued_contract_count"]) != int(group["valued_active_count"])
            or int(row["unsupported_contract_count"]) != int(group["unsupported_active_count"])
            or int(row["blocked_contract_count"]) != int(group["blocked_active_count"])
            or int(row["excluded_contract_count"]) != int(group["excluded_inactive_count"])
        ):
            raise ControlFailure("source_coverage_reconciliation", f"Stage 5B group population differs for {key}")
        status = str(group["coverage_status"])
        if status == "UNSUPPORTED_ACTIVE" and (
            int(row["valued_contract_count"]) != 0
            or float(row["pnl_eur"]) != 0.0 or float(row["pnl_chf"]) != 0.0
        ):
            raise ControlFailure("source_coverage_reconciliation", f"Unsupported Stage 5B aggregate is not empty for {key}")
        if status in ("EXCLUDED_INACTIVE", "NO_ACTIVE_EXPOSURE") and (
            int(row["valued_contract_count"]) != 0
            or float(row["pnl_eur"]) != 0.0 or float(row["pnl_chf"]) != 0.0
        ):
            raise ControlFailure("inactive_zero_reconciliation", f"Inactive Stage 5B P&L is nonzero for {key}")
        result[key] = row
    expected_keys = {
        (scenario, str(group["aggregation_level"]), str(group["aggregation_key"]))
        for scenario in range(1, 783) for group in coverage
    }
    if set(result) != expected_keys:
        raise ControlFailure("scenario_panel_integrity", "Stage 5B aggregation scenario/group panel differs")
    return result


def _replay_contract_totals(
    connection: sqlite3.Connection,
    replay_run_id: str,
) -> dict[tuple[int, str, str], dict[str, float | int]]:
    result: dict[tuple[int, str, str], dict[str, float | int]] = {}
    for level, group_column in EXPOSURE_GROUP_COLUMNS.items():
        query = f"""
            SELECT r.scenario_index, e.{group_column} AS aggregation_key,
                COUNT(*) AS contract_count,
                SUM(CASE WHEN r.outcome_status = 'VALUED' THEN 1 ELSE 0 END) AS valued_count,
                SUM(CASE WHEN r.outcome_status = 'EXCLUDED' THEN 1 ELSE 0 END) AS excluded_count,
                SUM(CASE WHEN r.outcome_status = 'UNSUPPORTED' THEN 1 ELSE 0 END) AS unsupported_count,
                SUM(CASE WHEN r.outcome_status = 'BLOCKED' THEN 1 ELSE 0 END) AS blocked_count,
                SUM(CASE WHEN r.outcome_status = 'VALUED' THEN r.pnl_eur ELSE 0 END) AS pnl_eur,
                SUM(CASE WHEN r.outcome_status = 'VALUED' THEN r.pnl_chf ELSE 0 END) AS pnl_chf
            FROM contract_pnl_results r
            JOIN contract_exposures e
              ON e.run_id = r.run_id AND e.contract_id = r.contract_id
            WHERE r.run_id = ?
            GROUP BY r.scenario_index, e.{group_column}
        """
        for row in _rows(connection, query, (replay_run_id,)):
            result[(int(row["scenario_index"]), level, str(row["aggregation_key"]))] = {
                name: (float(row[name]) if name in ("pnl_eur", "pnl_chf") else int(row[name]))
                for name in (
                    "contract_count", "valued_count", "excluded_count", "unsupported_count",
                    "blocked_count", "pnl_eur", "pnl_chf",
                )
            }
    return result


def _insert_coverage(
    connection: sqlite3.Connection,
    attribution_run_id: str,
    parametric_run_id: str,
    coverage: Sequence[dict[str, object]],
) -> None:
    connection.executemany(
        f"INSERT INTO {COVERAGE_TABLE} VALUES ({', '.join('?' for _ in range(14))})",
        [
            (
                attribution_run_id, parametric_run_id,
                row["historical_risk_run_id"],
                *_coverage_fields(row),
            )
            for row in coverage
        ],
    )


def _calculate(
    connection: sqlite3.Connection,
    attribution_run_id: str,
    source: dict[str, object],
    config: Stage5HConfig,
    passed: set[str],
    observations: dict[str, str],
) -> tuple[list[tuple[object, ...]], dict[str, int]]:
    parametric_id = str(source["parametric_run_id"])
    replay_id = str(source["replay_run_id"])
    coverage = _validate_coverage(connection, source, passed, observations)
    factors = _factor_panel(connection, source, config, passed, observations)
    scenarios = _scenario_panel(
        connection, replay_id, factors, passed, observations,
    )
    sensitivities = _load_sensitivities(
        connection, source, coverage, factors, config, passed, observations,
    )
    authoritative = _load_authoritative_aggregations(connection, replay_id, coverage)
    contract_totals = _replay_contract_totals(connection, replay_id)
    interaction_rows = _rows(
        connection,
        """SELECT * FROM parametric_interaction_scenarios
           WHERE parametric_run_id = ?
           ORDER BY scenario_index, aggregation_level, aggregation_key""",
        (parametric_id,),
    )
    if len(interaction_rows) != 782 * 18:
        raise ControlFailure("interaction_reconciliation", "Expected 14076 Stage 5D interaction rows")
    interactions = {
        (int(row["scenario_index"]), str(row["aggregation_level"]), str(row["aggregation_key"])): row
        for row in interaction_rows
    }
    if len(interactions) != 782 * 18:
        raise ControlFailure("interaction_reconciliation", "Stage 5D interaction keys are not unique")

    _insert_coverage(connection, attribution_run_id, parametric_id, coverage)
    coverage_by_key = {
        (str(row["aggregation_level"]), str(row["aggregation_key"])): row for row in coverage
    }
    base_fx = float(factors[-1]["base_value"])
    factor_records: list[tuple[object, ...]] = []
    component_records: list[tuple[object, ...]] = []
    aggregation_records: list[tuple[object, ...]] = []
    investigation_records: list[tuple[object, ...]] = []

    for scenario in scenarios:
        scenario_index = int(scenario["scenario_index"])
        scenario_date = str(scenario["scenario_date"])
        returns = scenario["factor_returns"]
        fx_return = float(scenario["fx_return_value"])
        per_group: dict[tuple[str, str], dict[str, object]] = {}

        for group in coverage:
            level, key = str(group["aggregation_level"]), str(group["aggregation_key"])
            group_key = (level, key)
            status = str(group["coverage_status"])
            auth = authoritative[(scenario_index, level, key)]
            contract_total = contract_totals.get((scenario_index, level, key))
            if contract_total is None:
                raise ControlFailure("scenario_panel_integrity", f"No contract replay totals for {(scenario_index, level, key)}")
            for field, stage5b_field in (
                ("contract_count", "contract_count"),
                ("valued_count", "valued_contract_count"),
                ("excluded_count", "excluded_contract_count"),
                ("unsupported_count", "unsupported_contract_count"),
                ("blocked_count", "blocked_contract_count"),
            ):
                if int(contract_total[field]) != int(auth[stage5b_field]):
                    raise ControlFailure("scenario_panel_integrity", f"Contract/aggregation count mismatch for {(scenario_index, level, key)}")
            for currency in ("pnl_eur", "pnl_chf"):
                if not _close(float(contract_total[currency]), float(auth[currency]), config):
                    raise ControlFailure("scenario_panel_integrity", f"Contract P&L does not reconcile for {(scenario_index, level, key)}")

            group_sensitivities = sensitivities[group_key]
            commodity_eur = 0.0
            commodity_chf = 0.0
            fx_eur = 0.0
            fx_chf = 0.0
            for factor, sensitivity in zip(factors, group_sensitivities, strict=True):
                factor_id = str(factor["factor_id"])
                ordinal = int(factor["factor_ordinal"])
                factor_type = str(factor["factor_type"])
                if status == "UNSUPPORTED_ACTIVE":
                    factor_record = (
                        attribution_run_id, parametric_id, replay_id, scenario_index,
                        scenario_date, level, key, status, factor_id, ordinal, factor_type,
                        None, None, None, None, None, None, None, None, None,
                    )
                else:
                    factor_return = fx_return if factor_type == "FX" else returns[factor_id]
                    sensitivity_eur = float(sensitivity["coefficient_eur"])
                    sensitivity_chf = float(sensitivity["coefficient_chf"])
                    if factor_type == "COMMODITY":
                        commodity_contribution_eur = sensitivity_eur * factor_return
                        commodity_contribution_chf = sensitivity_chf * factor_return
                        fx_contribution_eur = 0.0
                        fx_contribution_chf = 0.0
                        commodity_eur += commodity_contribution_eur
                        commodity_chf += commodity_contribution_chf
                    else:
                        commodity_contribution_eur = 0.0
                        commodity_contribution_chf = 0.0
                        fx_contribution_eur = 0.0
                        fx_contribution_chf = sensitivity_chf * factor_return
                        fx_chf += fx_contribution_chf
                    contribution_eur = commodity_contribution_eur + fx_contribution_eur
                    contribution_chf = commodity_contribution_chf + fx_contribution_chf
                    if not all(math.isfinite(value) for value in (
                        factor_return, sensitivity_eur, sensitivity_chf,
                        commodity_contribution_eur, commodity_contribution_chf,
                        fx_contribution_eur, fx_contribution_chf, contribution_eur, contribution_chf,
                    )):
                        raise ControlFailure("factor_contribution_reconciliation", f"Non-finite contribution for {group_key}/{factor_id}")
                    if status in ("EXCLUDED_INACTIVE", "NO_ACTIVE_EXPOSURE") and any((
                        sensitivity_eur != 0.0, sensitivity_chf != 0.0,
                        contribution_eur != 0.0, contribution_chf != 0.0,
                    )):
                        raise ControlFailure("inactive_zero_reconciliation", f"Inactive contribution is nonzero for {group_key}/{factor_id}")
                    factor_record = (
                        attribution_run_id, parametric_id, replay_id, scenario_index,
                        scenario_date, level, key, status, factor_id, ordinal, factor_type,
                        factor_return, sensitivity_eur, sensitivity_chf,
                        commodity_contribution_eur, commodity_contribution_chf,
                        fx_contribution_eur, fx_contribution_chf,
                        contribution_eur, contribution_chf,
                    )
                factor_records.append(factor_record)

            interaction_source = interactions[(scenario_index, level, key)]
            if str(interaction_source["coverage_status"]) != status:
                raise ControlFailure("interaction_reconciliation", f"Stage 5D interaction coverage differs for {group_key}")
            if status == "UNSUPPORTED_ACTIVE":
                if any(interaction_source[name] is not None for name in (
                    "exact_chf", "linear_chf", "interaction_chf", "residual_chf",
                )):
                    raise ControlFailure("interaction_reconciliation", f"Unsupported Stage 5D interaction is numeric for {group_key}")
                fields = (None,) * 12
                component_map = {
                    "coverage_status": status,
                    "authoritative_pnl_eur": None, "authoritative_pnl_chf": None,
                    "commodity_pnl_eur": None, "commodity_pnl_chf": None,
                    "fx_pnl_eur": None, "fx_pnl_chf": None,
                    "interaction_pnl_eur": None, "interaction_pnl_chf": None,
                    "residual_pnl_eur": None, "residual_pnl_chf": None,
                    "attributed_total_eur": None, "attributed_total_chf": None,
                }
            else:
                actual_eur, actual_chf = float(auth["pnl_eur"]), float(auth["pnl_chf"])
                if status in ("EXCLUDED_INACTIVE", "NO_ACTIVE_EXPOSURE") and (
                    actual_eur != 0.0 or actual_chf != 0.0
                    or commodity_eur != 0.0 or commodity_chf != 0.0 or fx_chf != 0.0
                ):
                    raise ControlFailure("inactive_zero_reconciliation", f"Inactive P&L or sensitivity is nonzero for {group_key}")
                interaction_chf = base_fx * commodity_eur * fx_return
                if (
                    not _finite(interaction_source["exact_chf"])
                    or not _finite(interaction_source["linear_chf"])
                    or not _finite(interaction_source["interaction_chf"])
                    or not _finite(interaction_source["residual_chf"])
                    or not _close(float(interaction_source["exact_chf"]), actual_chf, config)
                    or not _close(float(interaction_source["linear_chf"]), commodity_chf + fx_chf, config)
                    or not _close(float(interaction_source["interaction_chf"]), interaction_chf, config)
                ):
                    raise ControlFailure("interaction_reconciliation", f"Stage 5D interaction differs for {group_key}, scenario {scenario_index}")
                residual_eur = actual_eur - commodity_eur
                residual_chf = actual_chf - commodity_chf - fx_chf - interaction_chf
                tolerance_eur = config.absolute_tolerance + config.relative_tolerance * max(
                    abs(actual_eur), abs(commodity_eur),
                )
                tolerance_chf = config.absolute_tolerance + config.relative_tolerance * max(
                    abs(actual_chf), abs(commodity_chf), abs(fx_chf), abs(interaction_chf),
                )
                total_eur = commodity_eur + fx_eur + residual_eur
                total_chf = commodity_chf + fx_chf + interaction_chf + residual_chf
                component_map = {
                    "coverage_status": status,
                    "authoritative_pnl_eur": actual_eur, "authoritative_pnl_chf": actual_chf,
                    "commodity_pnl_eur": commodity_eur, "commodity_pnl_chf": commodity_chf,
                    "fx_pnl_eur": fx_eur, "fx_pnl_chf": fx_chf,
                    "interaction_pnl_eur": 0.0, "interaction_pnl_chf": interaction_chf,
                    "residual_pnl_eur": residual_eur, "residual_pnl_chf": residual_chf,
                    "attributed_total_eur": total_eur, "attributed_total_chf": total_chf,
                }
                fields = (
                    actual_eur, actual_chf, commodity_eur, commodity_chf,
                    fx_eur, fx_chf, 0.0, interaction_chf,
                    residual_eur, residual_chf, total_eur, total_chf,
                )
                if not _close(total_eur, actual_eur, config) or not _close(total_chf, actual_chf, config):
                    raise ControlFailure("factor_contribution_reconciliation", f"Attribution total differs from Stage 5B for {group_key}")
                for currency, residual, tolerance, actual, commodity, fx_amount, interaction in (
                    ("EUR", residual_eur, tolerance_eur, actual_eur, commodity_eur, 0.0, 0.0),
                    ("CHF", residual_chf, tolerance_chf, actual_chf, commodity_chf, fx_chf, interaction_chf),
                ):
                    if abs(residual) > tolerance:
                        investigation_records.append((
                            attribution_run_id, parametric_id, replay_id,
                            str(source["historical_risk_run_id"]), scenario_index,
                            scenario_date, level, key, currency, actual, commodity,
                            fx_amount, interaction, residual, tolerance,
                            f"Residual {residual} exceeds tolerance {tolerance}",
                        ))
                if not _close(
                    residual_chf, float(interaction_source["residual_chf"]), config,
                ):
                    raise ControlFailure("residual_tolerance_and_investigation", f"Stage 5D residual differs for {group_key}")

            component_records.append((
                attribution_run_id, replay_id, parametric_id, scenario_index,
                scenario_date, level, key, status, *fields,
            ))
            per_group[group_key] = component_map

        for level in DIMENSION_LEVELS:
            children = [row for row in coverage if row["aggregation_level"] == level]
            parent_key = ("PORTFOLIO", config.stage5d.stage5c.portfolio_id)
            parent = per_group[parent_key]
            for currency in ("EUR", "CHF"):
                amount_key = f"attributed_total_{currency.lower()}"
                measured_children = [
                    per_group[(level, str(child["aggregation_key"]))]
                    for child in children
                    if child["coverage_status"] != "UNSUPPORTED_ACTIVE"
                ]
                omitted = sum(
                    child["coverage_status"] == "UNSUPPORTED_ACTIVE" for child in children
                )
                if parent["coverage_status"] == "UNSUPPORTED_ACTIVE":
                    if measured_children:
                        raise ControlFailure("aggregation_reconciliation", f"Unsupported portfolio has measured {level}/{currency} children")
                    aggregation_records.append((
                        attribution_run_id, replay_id, scenario_index, scenario_date,
                        level, currency, "NOT_APPLICABLE", 0, omitted, None, None, None, None,
                    ))
                    continue
                parent_pnl = float(parent[amount_key])
                child_sum = sum(float(child[amount_key]) for child in measured_children)
                residual = abs(parent_pnl - child_sum)
                tolerance = config.absolute_tolerance + config.relative_tolerance * max(
                    abs(parent_pnl), abs(child_sum),
                )
                if residual > tolerance:
                    raise ControlFailure(
                        "aggregation_reconciliation",
                        f"Scenario {scenario_index}/{level}/{currency} residual {residual} exceeds {tolerance}",
                    )
                aggregation_records.append((
                    attribution_run_id, replay_id, scenario_index, scenario_date,
                    level, currency, "PASS", len(measured_children), omitted,
                    parent_pnl, child_sum, residual, tolerance,
                ))
                for component in (
                    "commodity", "fx", "interaction", "residual",
                ):
                    parent_value = float(parent[f"{component}_pnl_{currency.lower()}"])
                    child_component_sum = sum(
                        float(child[f"{component}_pnl_{currency.lower()}"])
                        for child in measured_children
                    )
                    if not _close(parent_value, child_component_sum, config):
                        raise ControlFailure(
                            "aggregation_reconciliation",
                            f"Scenario {scenario_index}/{level}/{currency}/{component} does not reconcile",
                        )

        connection.executemany(
            f"INSERT INTO {FACTOR_TABLE} VALUES ({', '.join('?' for _ in range(20))})",
            factor_records,
        )
        connection.executemany(
            f"INSERT INTO {COMPONENT_TABLE} VALUES ({', '.join('?' for _ in range(20))})",
            component_records,
        )
        connection.executemany(
            f"INSERT INTO {AGGREGATION_TABLE} VALUES ({', '.join('?' for _ in range(13))})",
            aggregation_records,
        )
        factor_records.clear()
        component_records.clear()
        aggregation_records.clear()

    if investigation_records:
        raise ResidualControlFailure(
            f"{len(investigation_records)} scenario/group/currency residuals exceed tolerance",
            investigation_records,
        )

    passed.update((
        "factor_contribution_reconciliation", "fx_attribution_reconciliation",
        "interaction_reconciliation", "residual_tolerance_and_investigation",
        "coverage_output_reconciliation", "inactive_zero_reconciliation",
        "aggregation_reconciliation",
    ))
    observations.update({
        "factor_contribution_reconciliation": "All factor streams reconcile to commodity plus FX",
        "fx_attribution_reconciliation": "EUR_CHF contributions reconcile in EUR and CHF",
        "interaction_reconciliation": "All CHF interactions match Stage 5D",
        "residual_tolerance_and_investigation": "All residuals are within configured tolerance",
        "coverage_output_reconciliation": "Coverage nullability and output populations reconcile",
        "inactive_zero_reconciliation": "Inactive zeros reconcile to sensitivities and Stage 5B P&L",
        "aggregation_reconciliation": "7820 scenario/dimension/currency reconciliations pass",
    })

    calculation_tables = (
        COVERAGE_TABLE, FACTOR_TABLE, COMPONENT_TABLE, AGGREGATION_TABLE,
    )
    observed_counts = {
        table: int(connection.execute(
            f"SELECT COUNT(*) FROM {table} WHERE attribution_run_id = ?",
            (attribution_run_id,),
        ).fetchone()[0])
        for table in calculation_tables
    }
    expected_outputs = {
        COVERAGE_TABLE: 18,
        FACTOR_TABLE: 1_365_372,
        COMPONENT_TABLE: 14_076,
        AGGREGATION_TABLE: 7_820,
    }
    if observed_counts != expected_outputs:
        raise ControlFailure("output_reconciliation", f"Stage 5H output counts differ: {observed_counts}")
    passed.add("output_reconciliation")
    observations["output_reconciliation"] = f"Persisted calculation counts={observed_counts}; controls=14"
    return investigation_records, observed_counts


def _validate_config(config: Stage5HConfig) -> None:
    expected = {
        "stage": "5H",
        "configuration_version": "stage5h-1.0",
        "method": "HISTORICAL_REPLAY_FACTOR_ATTRIBUTION",
        "absolute_tolerance": 1e-9,
        "relative_tolerance": 1e-10,
        "expected_scenarios": 782,
        "expected_groups": 18,
        "commodity_factor_count": 96,
        "factor_count": 97,
        "factor_order": list(MARKETS),
        "forward_ranks": 24,
        "currencies": ["EUR", "CHF"],
        "fx_quote_convention": "CHF_PER_EUR",
        "energy_unit": "MWh",
        "commodity_price_unit": "EUR/MWh",
    }
    try:
        snapshot = json.loads(config.configuration_snapshot)
    except (TypeError, ValueError) as error:
        raise ValueError("Invalid Stage 5H configuration snapshot") from error
    if (
        snapshot != expected
        or config.configuration_version != "stage5h-1.0"
        or config.method != "HISTORICAL_REPLAY_FACTOR_ATTRIBUTION"
        or config.absolute_tolerance != 1e-9
        or config.relative_tolerance != 1e-10
        or len(config.configuration_hash) != 64
        or hashlib.sha256(config.configuration_snapshot.encode("utf-8")).hexdigest()
            != config.configuration_hash
        or config.stage5d.configuration_version != "stage5d-1.0"
    ):
        raise ValueError("Invalid Stage 5H historical replay attribution configuration")


def run_historical_replay_pnl_attribution(
    connection: sqlite3.Connection,
    attribution_run_id: str,
    parametric_run_id: str,
    config: Stage5HConfig,
    *,
    rerun_version: int = 0,
    rerun_reason: str | None = None,
    completed_at: datetime | None = None,
) -> HistoricalReplayAttributionRunSummary:
    """Run Stage 5H atomically, retaining provenance and residual evidence on failure."""
    _validate_config(config)
    if any(
        not isinstance(value, str) or not value.strip()
        for value in (attribution_run_id, parametric_run_id)
    ):
        raise ValueError("Attribution and Stage 5D run IDs must be non-empty strings")
    if isinstance(rerun_version, bool) or not isinstance(rerun_version, int) or rerun_version < 0:
        raise ValueError("rerun_version must be a non-negative integer")
    if rerun_version > 0 and (not isinstance(rerun_reason, str) or not rerun_reason.strip()):
        raise ValueError("An explicit rerun requires a reason")
    if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise ValueError("Stage 5H requires SQLite foreign key enforcement")
    if connection.in_transaction:
        raise ValueError("Stage 5H requires a connection without an active transaction")
    timestamp = completed_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    stamp = timestamp.isoformat()

    connection.execute("BEGIN IMMEDIATE")
    try:
        prior_success = connection.execute(
            f"""SELECT MAX(rerun_version) FROM {SUMMARY_TABLE}
                WHERE requested_parametric_run_id = ? AND configuration_hash = ?
                  AND run_status = 'SUCCESS'""",
            (parametric_run_id, config.configuration_hash),
        ).fetchone()[0]
        expected_version = 0 if prior_success is None else int(prior_success) + 1
        if rerun_version != expected_version:
            raise ValueError(f"Duplicate or invalid execution key; expected rerun_version {expected_version}")

        source = _one(
            connection,
            "SELECT * FROM parametric_risk_run_summary WHERE parametric_run_id = ?",
            (parametric_run_id,),
        )
        lineage = tuple(source[name] for name in (
            "replay_run_id", "historical_risk_run_id", "valuation_run_id", "exposure_run_id",
        )) if source else (None, None, None, None)
        if attribution_run_id in (parametric_run_id, *lineage):
            raise ValueError("Attribution run ID must differ from every available upstream run ID")
        try:
            connection.execute(
                f"""INSERT INTO {SUMMARY_TABLE} (
                    attribution_run_id, requested_parametric_run_id, parametric_run_id,
                    replay_run_id, historical_risk_run_id, valuation_run_id, exposure_run_id,
                    configuration_version, configuration_hash, configuration_snapshot,
                    valuation_date, rerun_version, rerun_reason, run_status, started_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'RUNNING', ?)""",
                (
                    attribution_run_id, parametric_run_id,
                    parametric_run_id if source else None, *lineage,
                    config.configuration_version, config.configuration_hash,
                    config.configuration_snapshot, config.stage5d.stage5c.valuation_date.isoformat(),
                    rerun_version, rerun_reason, stamp,
                ),
            )
        except sqlite3.IntegrityError as error:
            raise ValueError("Duplicate or invalid Stage 5H run identity or execution key") from error

        passed: set[str] = set()
        observations: dict[str, str] = {}
        failure: ControlFailure | None = None
        captured = _collect_inputs(connection, source, parametric_run_id, config)
        _persist_inputs(connection, attribution_run_id, captured)
        try:
            _validate_input_provenance(
                connection, parametric_run_id, captured, passed, observations,
            )
        except ControlFailure as error:
            failure = error

        investigations: list[tuple[object, ...]] = []
        if failure is None:
            connection.execute("SAVEPOINT stage5h_calculation")
            try:
                source = _validate_source(
                    connection, source, config, passed, observations,
                )
                investigation_rows, _ = _calculate(
                    connection, attribution_run_id, source, config, passed, observations,
                )
                investigations.extend(investigation_rows)
                current = _collect_inputs(connection, source, parametric_run_id, config)
                if not _same_fingerprints(captured, current):
                    raise ControlFailure(
                        "input_provenance_integrity",
                        "One or more Stage 5H source fingerprints changed during calculation",
                    )
            except ResidualControlFailure as error:
                connection.execute("ROLLBACK TO SAVEPOINT stage5h_calculation")
                current = _collect_inputs(connection, source, parametric_run_id, config)
                if _same_fingerprints(captured, current):
                    failure = error
                    investigations.extend(error.investigations)
                else:
                    failure = ControlFailure(
                        "input_provenance_integrity",
                        "Source fingerprints changed during residual investigation",
                    )
            except ControlFailure as error:
                failure = error
                connection.execute("ROLLBACK TO SAVEPOINT stage5h_calculation")
            finally:
                connection.execute("RELEASE SAVEPOINT stage5h_calculation")

        if failure is not None and investigations:
            connection.executemany(
                f"INSERT INTO {INVESTIGATION_TABLE} VALUES ({', '.join('?' for _ in range(16))})",
                investigations,
            )

        controls: list[tuple[object, ...]] = []
        failed_count = 0
        for name in BLOCKING_CONTROLS:
            ok = name in passed and (failure is None or failure.control != name)
            status = "PASS" if ok else "FAIL"
            observed = observations.get(name, "reconciled") if ok else (
                str(failure) if failure is not None and failure.control == name
                else "not evaluated because an earlier control failed"
            )
            controls.append((
                attribution_run_id, name, "BLOCKING", status,
                CONTROL_EXPECTATIONS[name], observed, None if ok else observed, stamp,
            ))
            failed_count += int(not ok)
        connection.executemany(
            f"INSERT INTO {CONTROL_TABLE} VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            controls,
        )

        run_status = "FAILED" if failure is not None else "SUCCESS"
        coverage_status = "FAILED" if failure is not None else str(source["coverage_status"])
        if failure is None:
            summary_values = (
                run_status, coverage_status, stamp, 0, 782, 18,
                1_365_372, 14_076, 7_820, 1, attribution_run_id,
            )
        else:
            summary_values = (
                run_status, coverage_status, stamp, failed_count, 0, 0,
                0, 0, 0, 0, attribution_run_id,
            )
        connection.execute(
            f"""UPDATE {SUMMARY_TABLE}
                SET run_status = ?, coverage_status = ?, completed_at = ?,
                    blocking_control_count = ?, scenario_count = ?, aggregation_group_count = ?,
                    factor_contribution_count = ?, group_component_count = ?,
                    aggregation_reconciliation_count = ?, is_reconciled = ?
                WHERE attribution_run_id = ?""",
            summary_values,
        )
        reconciliation = connection.execute(
            """SELECT counts_reconcile FROM historical_replay_pnl_attribution_run_reconciliation
               WHERE attribution_run_id = ?""",
            (attribution_run_id,),
        ).fetchone()
        if reconciliation is None or reconciliation[0] != 1:
            raise ValueError("Persisted Stage 5H run does not reconcile")
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise

    return HistoricalReplayAttributionRunSummary(
        attribution_run_id, run_status, coverage_status, failed_count, failure is None,
    )
