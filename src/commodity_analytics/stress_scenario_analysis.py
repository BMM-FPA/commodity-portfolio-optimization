"""Deterministic, coverage-aware Stage 5G stress-scenario analysis."""

from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
import math
import sqlite3
import struct
from typing import Iterable, Sequence

from commodity_analytics.parametric_controls import (
    DATASETS, MARKET_DATASETS, ControlFailure, fingerprint, source_rows,
)
from commodity_analytics.stage5g_config import (
    EXPECTED_SCENARIOS, MARKETS, Stage5GConfig, StressScenarioDefinition,
)
from commodity_analytics.stress_scenario_controls import (
    BLOCKING_CONTROLS, CONTROL_EXPECTATIONS, EXPECTED_COUNTS, INPUT_DATASETS,
    SCENARIO_IDS, STAGE5G_DATASETS,
)
from commodity_analytics.stress_scenario_models import StressScenarioRunSummary
from commodity_analytics.volatility_controls import PARAMETRIC_DATASETS

REQUIRED_SOURCE_DATASETS = frozenset((
    "run_manifest", "valuation_runs", "valuation_run_summary", "contracts",
    "exposure_run_summary", "contract_exposures", "exposure_aggregations",
    "pnl_run_summary", "pnl_run_inputs", "pnl_scenarios", "contract_pnl_results",
    "pnl_aggregations", "historical_risk_run_summary", "historical_risk_inputs",
    "historical_risk_group_coverage", "calendar", "forward_curves", "fx_rates", "markets",
))


def _rows(
    connection: sqlite3.Connection, query: str, parameters: Sequence[object] = (),
) -> tuple[dict[str, object], ...]:
    cursor = connection.execute(query, parameters)
    names = [item[0] for item in cursor.description or ()]
    return tuple(dict(zip(names, row, strict=True)) for row in cursor)


def _one(
    connection: sqlite3.Connection, query: str, parameters: Sequence[object] = (),
) -> dict[str, object] | None:
    rows = _rows(connection, query, parameters)
    return rows[0] if len(rows) == 1 else None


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
    connection: sqlite3.Connection, table: str, run_column: str, run_id: str,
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


def _canonical_json(value: object) -> bytes:
    def safe(item: object) -> object:
        if isinstance(item, float):
            if not math.isfinite(item):
                raise ValueError("Fingerprint values must be finite")
            return {"f64": struct.pack(">d", 0.0 if item == 0 else item).hex()}
        if isinstance(item, dict):
            return {str(key): safe(val) for key, val in item.items()}
        if isinstance(item, (list, tuple)):
            return [safe(val) for val in item]
        if item is None or isinstance(item, (str, int, bool)):
            return item
        return str(item)

    return json.dumps(safe(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _hash_records(tag: str, metadata: object, records: Iterable[object]) -> str:
    digest = hashlib.sha256()
    digest.update(tag.encode("ascii") + b"\0")
    digest.update(_canonical_json(metadata))
    for record in records:
        digest.update(_canonical_json(record))
        digest.update(b"\n")
    return digest.hexdigest()


def _validate_config(config: Stage5GConfig) -> None:
    try:
        snapshot = json.loads(config.configuration_snapshot)
    except (TypeError, ValueError) as error:
        raise ValueError("Invalid Stage 5G configuration snapshot") from error
    expected_snapshot = {
        "stage": "5G",
        "configuration_version": "stage5g-1.0",
        "catalog_version": "stage5g-synthetic-1.0",
        "aggregation_absolute_tolerance": 1e-9,
        "aggregation_relative_tolerance": 1e-10,
        "scenarios": list(EXPECTED_SCENARIOS),
    }
    if (
        not isinstance(snapshot, dict)
        or snapshot != expected_snapshot
        or tuple(_definition_document(row) for row in config.scenarios) != EXPECTED_SCENARIOS
        or snapshot.get("stage") != "5G"
        or snapshot.get("configuration_version") != "stage5g-1.0"
        or snapshot.get("catalog_version") != "stage5g-synthetic-1.0"
        or config.configuration_version != "stage5g-1.0"
        or config.catalog_version != "stage5g-synthetic-1.0"
        or len(config.scenarios) != 8
        or tuple(row.scenario_id for row in config.scenarios) != SCENARIO_IDS
        or config.aggregation_absolute_tolerance != 1e-9
        or config.aggregation_relative_tolerance != 1e-10
        or hashlib.sha256(config.configuration_snapshot.encode("utf-8")).hexdigest()
        != config.configuration_hash
    ):
        raise ValueError("Stage 5G configuration differs from the approved synthetic catalog")
    if (
        config.stage5d.configuration_version != "stage5d-1.0"
        or config.stage5d.stage5b.markets != MARKETS
        or config.stage5d.stage5b.forward_ranks != 24
        or config.stage5d.stage5c.expected_aggregation_groups != 18
    ):
        raise ValueError("Stage 5G requires the approved Stage 5D factor and group contract")


def _capture_inputs(
    connection: sqlite3.Connection,
    stress_scenario_run_id: str,
    parametric_run_id: str,
    source: dict[str, object] | None,
    config: Stage5GConfig,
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
    records: list[tuple[object, ...]] = []

    def add(
        name: str,
        source_run_id: str | None,
        scope: str,
        result: tuple[int, str] | None,
        reason: str | None = None,
        missing: bool = False,
    ) -> None:
        if result is None:
            status = "MISSING" if missing else "NOT_EVALUATED"
            count, digest = None, None
            status_reason = reason or "Required source dataset is unavailable"
        elif result[0] == 0 and (
            name in REQUIRED_SOURCE_DATASETS or name in STAGE5G_DATASETS
        ):
            status, count, digest = "MISSING", None, None
            status_reason = reason or "Required source dataset has no rows"
        else:
            status, count, digest = "PRESENT", result[0], result[1]
            status_reason = None
        records.append((
            stress_scenario_run_id, name, source_run_id, scope, "stage5g-input-v1",
            count, digest, status, status_reason,
        ))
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
            add(dataset, None, "Stage 5D lineage unavailable", None)
            continue
        source_id = _source_id(dataset, source_ids)
        if dataset == "contracts":
            scope = f"portfolio_id={portfolio}"
        elif dataset in MARKET_DATASETS:
            scope = f"window={start}..{end}" if dataset != "markets" else "all markets"
        else:
            scope = f"run_id={source_id}"
        recorded_source_id = None if dataset == "contracts" or dataset in MARKET_DATASETS else source_id
        try:
            result = fingerprint(source_rows(
                connection, dataset, source_id, start, end, portfolio,
            ))
        except (sqlite3.OperationalError, ValueError) as error:
            add(
                dataset, recorded_source_id, scope, None,
                f"Source query unavailable: {error}", missing=True,
            )
            continue
        add(dataset, recorded_source_id, scope, result)

    for dataset in PARAMETRIC_DATASETS:
        if source is None:
            add(dataset, None, "Stage 5D run unavailable", None)
            continue
        try:
            result = _table_fingerprint(
                connection, dataset, "parametric_run_id", parametric_run_id,
            )
        except (sqlite3.OperationalError, ValueError) as error:
            add(
                dataset, parametric_run_id, f"parametric_run_id={parametric_run_id}",
                None, f"Stage 5D dataset unavailable: {error}", missing=True,
            )
            continue
        add(dataset, parametric_run_id, f"parametric_run_id={parametric_run_id}", result)

    if len(records) != 36:
        raise ValueError(f"Expected 36 input provenance records, found {len(records)}")
    connection.executemany(
        "INSERT INTO stress_scenario_inputs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        records,
    )

    if source is not None:
        try:
            original_inputs = {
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
            original = original_inputs.get(dataset)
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
        if any(captured[name]["presence_status"] != "PRESENT" for name in STAGE5G_DATASETS):
            missing = [
                name for name in STAGE5G_DATASETS
                if captured[name]["presence_status"] != "PRESENT"
            ]
            raise ControlFailure(
                "input_provenance_integrity",
                f"One or more Stage 5D output snapshots are missing: {missing}",
            )
    return captured


def _validate_source(
    connection: sqlite3.Connection,
    source: dict[str, object] | None,
    config: Stage5GConfig,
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
            "Stage 5D must be successful, reconciled, configuration matched, and have consistent lineage",
        )
    reconciliation = _one(
        connection,
        "SELECT * FROM parametric_risk_run_reconciliation WHERE parametric_run_id = ?",
        (str(source["parametric_run_id"]),),
    )
    if reconciliation is None or reconciliation["is_reconciled"] != 1:
        raise ControlFailure("source_run_eligibility", "Stage 5D reconciliation view does not pass")
    passed.add("source_run_eligibility")
    observations["source_run_eligibility"] = (
        f"parametric={source['parametric_run_id']}, upstream={lineage}"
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
    stage5d_coverage = _rows(
        connection,
        """SELECT * FROM parametric_risk_group_coverage
           WHERE parametric_run_id = ? ORDER BY aggregation_level, aggregation_key""",
        (parametric_id,),
    )
    historical_coverage = _rows(
        connection,
        """SELECT * FROM historical_risk_group_coverage
           WHERE run_id = ? ORDER BY aggregation_level, aggregation_key""",
        (historical_id,),
    )
    if len(stage5d_coverage) != 18 or len(historical_coverage) != 18:
        raise ControlFailure(
            "source_coverage_reconciliation", "Expected 18 Stage 5C.1 and Stage 5D groups",
        )
    if any(row["coverage_status"] == "BLOCKED" for row in stage5d_coverage):
        raise ControlFailure("source_coverage_reconciliation", "Stage 5D contains a blocked group")
    if any(
        _coverage_fields(left) != _coverage_fields(right)
        for left, right in zip(stage5d_coverage, historical_coverage, strict=True)
    ):
        raise ControlFailure(
            "source_coverage_reconciliation", "Stage 5D coverage differs from Stage 5C.1",
        )
    passed.add("source_coverage_reconciliation")
    observations["source_coverage_reconciliation"] = "18 Stage 5C.1 and Stage 5D groups match"
    passed.add("group_coverage_reconciliation")
    observations["group_coverage_reconciliation"] = "18 non-blocked coverage classifications retained"
    return tuple(stage5d_coverage)


def _close(left: float, right: float, config: Stage5GConfig) -> bool:
    return (
        math.isfinite(left) and math.isfinite(right)
        and abs(left - right) <= config.aggregation_absolute_tolerance
        + config.aggregation_relative_tolerance * max(abs(left), abs(right))
    )


def _load_factor_and_sensitivity_inputs(
    connection: sqlite3.Connection,
    source: dict[str, object],
    coverage: Sequence[dict[str, object]],
    config: Stage5GConfig,
    passed: set[str],
    observations: dict[str, str],
) -> tuple[list[dict[str, object]], dict[tuple[str, int], dict[str, object]],
           dict[tuple[str, str, str], float | None]]:
    parametric_id = str(source["parametric_run_id"])
    factors = _rows(
        connection,
        """SELECT * FROM parametric_risk_factors
           WHERE parametric_run_id = ? ORDER BY factor_ordinal""",
        (parametric_id,),
    )
    expected_ids = [
        f"{market}:{rank}"
        for market in config.stage5d.stage5b.markets
        for rank in range(1, config.stage5d.stage5b.forward_ranks + 1)
    ] + ["EUR_CHF"]
    if len(factors) != 97 or [str(row["factor_id"]) for row in factors] != expected_ids:
        raise ControlFailure(
            "factor_identity_reconciliation", "Stage 5D factor IDs or order differ from the approved 97",
        )
    for index, row in enumerate(factors, start=1):
        expected = (
            index,
            "FX" if index == 97 else "COMMODITY",
            None if index == 97 else expected_ids[index - 1].split(":")[0],
            None if index == 97 else int(expected_ids[index - 1].split(":")[1]),
        )
        actual = (
            int(row["factor_ordinal"]), str(row["factor_type"]),
            row["market_id"], row["curve_rank"],
        )
        if actual != expected or not math.isfinite(float(row["base_value"])) or float(row["base_value"]) <= 0:
            raise ControlFailure(
                "factor_identity_reconciliation", f"Invalid factor identity/base value at ordinal {index}",
            )
    passed.add("factor_identity_reconciliation")
    observations["factor_identity_reconciliation"] = "96 ordered commodity factors followed by EUR_CHF"

    valuation_date = str(source["valuation_date"])
    curve_rows = _rows(
        connection,
        """SELECT market_id, curve_rank, delivery_month, forward_price_eur_mwh
           FROM forward_curves WHERE valuation_date = ?
           ORDER BY market_id, curve_rank""",
        (valuation_date,),
    )
    if len(curve_rows) != 96:
        raise ControlFailure("base_curve_mapping", "Expected 96 valuation-date forward curves")
    curve_map: dict[tuple[str, int], dict[str, object]] = {}
    for row in curve_rows:
        key = (str(row["market_id"]), int(row["curve_rank"]))
        if key in curve_map or key[0] not in MARKETS or not 1 <= key[1] <= 24:
            raise ControlFailure("base_curve_mapping", f"Duplicate or unsupported curve mapping {key}")
        if (
            not isinstance(row["delivery_month"], str)
            or not math.isfinite(float(row["forward_price_eur_mwh"]))
            or float(row["forward_price_eur_mwh"]) <= 0
        ):
            raise ControlFailure("base_curve_mapping", f"Invalid base curve row {key}")
        try:
            date.fromisoformat(str(row["delivery_month"]))
        except ValueError as error:
            raise ControlFailure(
                "base_curve_mapping", f"Invalid delivery month {row['delivery_month']!r}",
            ) from error
        curve_map[key] = row
    if set(curve_map) != {
        (market, rank) for market in MARKETS for rank in range(1, 25)
    }:
        raise ControlFailure("base_curve_mapping", "Valuation-date market/rank curve map is incomplete")

    for row in factors[:96]:
        curve = curve_map[(str(row["market_id"]), int(row["curve_rank"]))]
        if not _close(float(row["base_value"]), float(curve["forward_price_eur_mwh"]), config):
            raise ControlFailure("base_curve_mapping", f"Stage 5D base price differs for {row['factor_id']}")
    fx_rows = _rows(
        connection,
        """SELECT rate_chf_per_eur, quote_convention FROM fx_rates
           WHERE fx_date = ? ORDER BY fx_date""",
        (valuation_date,),
    )
    if (
        len(fx_rows) != 1 or fx_rows[0]["quote_convention"] != "CHF_PER_EUR"
        or not math.isfinite(float(fx_rows[0]["rate_chf_per_eur"]))
        or float(fx_rows[0]["rate_chf_per_eur"]) <= 0
        or not _close(float(factors[-1]["base_value"]), float(fx_rows[0]["rate_chf_per_eur"]), config)
    ):
        raise ControlFailure("base_curve_mapping", "EUR_CHF base value differs from CHF_PER_EUR source rate")
    passed.add("base_curve_mapping")
    observations["base_curve_mapping"] = "96 EUR/MWh curves and one CHF_PER_EUR rate reconcile"

    sensitivity_rows = _rows(
        connection,
        """SELECT * FROM parametric_group_sensitivities
           WHERE parametric_run_id = ?
           ORDER BY aggregation_level, aggregation_key, factor_id""",
        (parametric_id,),
    )
    if len(sensitivity_rows) != 18 * 97:
        raise ControlFailure("group_sensitivity_reconciliation", "Expected 1746 Stage 5D sensitivities")
    coverage_index = {
        (str(row["aggregation_level"]), str(row["aggregation_key"])): row for row in coverage
    }
    factor_ids = [str(row["factor_id"]) for row in factors]
    grouped: dict[tuple[str, str], dict[str, dict[str, object]]] = {}
    for row in sensitivity_rows:
        key = (str(row["aggregation_level"]), str(row["aggregation_key"]))
        factor_id = str(row["factor_id"])
        if key not in coverage_index or factor_id in grouped.setdefault(key, {}):
            raise ControlFailure(
                "group_sensitivity_reconciliation", f"Duplicate or unknown sensitivity key {key}/{factor_id}",
            )
        grouped[key][factor_id] = row

    sensitivities: dict[tuple[str, str, str], float | None] = {}
    fx = float(factors[-1]["base_value"])
    for group in coverage:
        key = (str(group["aggregation_level"]), str(group["aggregation_key"]))
        status = str(group["coverage_status"])
        group_rows = grouped.get(key, {})
        if len(group_rows) != 97:
            raise ControlFailure("group_sensitivity_reconciliation", f"Missing factor sensitivities for {key}")
        for factor_id in factor_ids:
            row = group_rows.get(factor_id)
            if row is None or str(row["coverage_status"]) != status:
                raise ControlFailure("group_sensitivity_reconciliation", f"Coverage/factor mismatch for {key}")
            eur_value, chf_value = row["coefficient_eur"], row["coefficient_chf"]
            if status == "UNSUPPORTED_ACTIVE":
                if eur_value is not None or chf_value is not None or row["signed_mwh"] is not None:
                    raise ControlFailure(
                        "group_sensitivity_reconciliation", f"Unsupported sensitivity is numeric for {key}",
                    )
                sensitivities[(key[0], key[1], factor_id)] = None
                sensitivities[(key[0], key[1], f"{factor_id}:CHF")] = None
                continue
            if (
                eur_value is None or chf_value is None
                or not math.isfinite(float(eur_value)) or not math.isfinite(float(chf_value))
            ):
                raise ControlFailure(
                    "group_sensitivity_reconciliation", f"Missing/non-finite sensitivity for {key}/{factor_id}",
                )
            eur_value, chf_value = float(eur_value), float(chf_value)
            signed_mwh = row["signed_mwh"]
            if factor_id == "EUR_CHF":
                if signed_mwh is not None or not _close(eur_value, 0.0, config):
                    raise ControlFailure(
                        "group_sensitivity_reconciliation",
                        f"EUR_CHF sensitivity or signed MWh is invalid for {key}",
                    )
            else:
                if signed_mwh is None or not math.isfinite(float(signed_mwh)):
                    raise ControlFailure(
                        "group_sensitivity_reconciliation",
                        f"Commodity signed MWh is missing/non-finite for {key}/{factor_id}",
                    )
                base_price = float(factors[factor_ids.index(factor_id)]["base_value"])
                if (
                    not _close(eur_value, float(signed_mwh) * base_price, config)
                    or not _close(chf_value, fx * eur_value, config)
                ):
                    raise ControlFailure(
                        "group_sensitivity_reconciliation",
                        f"Commodity EUR/CHF sensitivity differs for {key}/{factor_id}",
                    )
            if status in ("EXCLUDED_INACTIVE", "NO_ACTIVE_EXPOSURE") and (
                eur_value != 0.0 or chf_value != 0.0
                or (factor_id != "EUR_CHF" and float(signed_mwh) != 0.0)
            ):
                raise ControlFailure(
                    "group_sensitivity_reconciliation", f"Inactive sensitivity is non-zero for {key}",
                )
            sensitivities[(key[0], key[1], factor_id)] = eur_value
            sensitivities[(key[0], key[1], f"{factor_id}:CHF")] = chf_value

    levels = ("BOOK", "COMMODITY", "MARKET", "DIRECTION", "CONTRACT_STATUS")
    portfolio_id = config.stage5d.stage5c.portfolio_id
    for level in levels:
        children = [row for row in coverage if row["aggregation_level"] == level]
        for factor_id in factor_ids:
            for suffix in ("", ":CHF"):
                sensitivity_id = f"{factor_id}{suffix}"
                parent = sensitivities[("PORTFOLIO", portfolio_id, sensitivity_id)]
                child_values = [
                    sensitivities[(level, str(row["aggregation_key"]), sensitivity_id)]
                    for row in children
                ]
                measured_values = [value for value in child_values if value is not None]
                if parent is None:
                    if measured_values:
                        raise ControlFailure(
                            "group_sensitivity_reconciliation",
                            f"Unsupported portfolio has measured {level} sensitivities for {sensitivity_id}",
                        )
                    continue
                if not _close(sum(measured_values), parent, config):
                    raise ControlFailure(
                        "group_sensitivity_reconciliation",
                        f"{level} sensitivities do not reconcile for {sensitivity_id}",
                    )
    passed.add("group_sensitivity_reconciliation")
    observations["group_sensitivity_reconciliation"] = "1746 ordered EUR/CHF sensitivities reconcile"
    return factors, curve_map, sensitivities


def _definition_document(scenario: StressScenarioDefinition) -> dict[str, object]:
    return {
        "scenario_id": scenario.scenario_id,
        "description": scenario.description,
        "profile": scenario.profile,
        "market_shocks": dict(scenario.market_shocks),
        "rank_buckets": [list(row) for row in scenario.rank_buckets],
        "month_shocks": [list(row) for row in scenario.month_shocks],
        "fx_shock": scenario.fx_shock,
    }


def _resolve_shocks(
    scenarios: Sequence[StressScenarioDefinition],
    factors: Sequence[dict[str, object]],
    curve_map: dict[tuple[str, int], dict[str, object]],
) -> dict[str, tuple[float, ...]]:
    resolved: dict[str, tuple[float, ...]] = {}
    for scenario in scenarios:
        if scenario.profile == "MARKET":
            market_shocks = dict(scenario.market_shocks)
            if set(market_shocks) != set(MARKETS):
                raise ControlFailure(
                    "scenario_definition_integrity", f"Market profile is incomplete: {scenario.scenario_id}",
                )
            shocks = tuple(
                float(scenario.fx_shock)
                if str(factor["factor_id"]) == "EUR_CHF"
                else float(market_shocks[str(factor["market_id"])])
                for factor in factors
            )
        elif scenario.profile == "RANK":
            buckets = scenario.rank_buckets
            if not buckets or any(
                (buckets[index][1] + 1 != buckets[index + 1][0])
                for index in range(len(buckets) - 1)
            ) or buckets[0][0] != 1 or buckets[-1][1] != 24:
                raise ControlFailure(
                    "scenario_definition_integrity", f"Rank buckets are incomplete: {scenario.scenario_id}",
                )
            shocks = tuple(
                float(scenario.fx_shock)
                if str(factor["factor_id"]) == "EUR_CHF"
                else next(
                    float(shock) for first, last, shock in buckets
                    if first <= int(factor["curve_rank"]) <= last
                )
                for factor in factors
            )
        elif scenario.profile == "SEASONAL":
            month_shocks = dict(scenario.month_shocks)
            if set(month_shocks) != set(range(1, 13)):
                raise ControlFailure(
                    "scenario_definition_integrity", f"Seasonal month map is incomplete: {scenario.scenario_id}",
                )
            factor_shocks: list[float] = []
            for factor in factors:
                if str(factor["factor_id"]) == "EUR_CHF":
                    factor_shocks.append(float(scenario.fx_shock))
                    continue
                delivery_month = str(
                    curve_map[(str(factor["market_id"]), int(factor["curve_rank"]))]["delivery_month"]
                )
                try:
                    month = date.fromisoformat(delivery_month).month
                except ValueError as error:
                    raise ControlFailure(
                        "base_curve_mapping", f"Invalid delivery month {delivery_month!r}",
                    ) from error
                if not 1 <= month <= 12:
                    raise ControlFailure(
                        "base_curve_mapping", f"Invalid delivery month {delivery_month!r}",
                    )
                factor_shocks.append(float(month_shocks[month]))
            shocks = tuple(factor_shocks)
        else:
            raise ControlFailure(
                "scenario_definition_integrity", f"Unknown profile {scenario.profile!r}",
            )
        if (
            len(shocks) != 97 or not all(math.isfinite(value) and value > -1 for value in shocks)
            or not math.isfinite(scenario.fx_shock) or scenario.fx_shock <= -1
            or shocks[-1] != scenario.fx_shock
        ):
            raise ControlFailure(
                "factor_shock_integrity", f"Invalid 97-factor shock vector for {scenario.scenario_id}",
            )
        resolved[scenario.scenario_id] = shocks
    return resolved


def _definition_fingerprint(
    scenario: StressScenarioDefinition, shocks: Sequence[float],
) -> str:
    return _hash_records(
        "STAGE5G-SCENARIO-V1",
        _definition_document(scenario),
        (struct.pack(">Qd", index, 0.0 if shock == 0 else shock) for index, shock in enumerate(shocks, 1)),
    )


def _result_fingerprint(record: Sequence[object]) -> str:
    return _hash_records("STAGE5G-PNL-RESULT-V1", None, (tuple(record),))


def _calculate(
    connection: sqlite3.Connection,
    stress_scenario_run_id: str,
    source: dict[str, object],
    config: Stage5GConfig,
    passed: set[str],
    observations: dict[str, str],
) -> dict[str, object]:
    _validate_source(connection, source, config, passed, observations)
    parametric_id = str(source["parametric_run_id"])
    coverage = _validate_coverage(connection, source, passed, observations)
    factors, curve_map, sensitivities = _load_factor_and_sensitivity_inputs(
        connection, source, coverage, config, passed, observations,
    )
    definitions = config.scenarios
    if tuple(item.scenario_id for item in definitions) != SCENARIO_IDS:
        raise ControlFailure("scenario_definition_integrity", "Scenario IDs or catalog order differ")
    passed.add("scenario_definition_integrity")
    observations["scenario_definition_integrity"] = (
        f"{len(definitions)} immutable definitions, catalog={config.catalog_version}"
    )

    shocks_by_scenario = _resolve_shocks(definitions, factors, curve_map)
    passed.add("factor_shock_integrity")
    observations["factor_shock_integrity"] = "Eight scenarios each resolve to 97 ordered simple returns"

    definition_rows: list[tuple[object, ...]] = []
    shock_rows: list[tuple[object, ...]] = []
    scenario_fingerprints: dict[str, str] = {}
    for scenario in definitions:
        definition_json = json.dumps(
            _definition_document(scenario), sort_keys=True, separators=(",", ":"), allow_nan=False,
        )
        shocks = shocks_by_scenario[scenario.scenario_id]
        scenario_fingerprint = _definition_fingerprint(scenario, shocks)
        scenario_fingerprints[scenario.scenario_id] = scenario_fingerprint
        definition_rows.append((
            stress_scenario_run_id, parametric_id, scenario.scenario_id,
            config.catalog_version, scenario.description, scenario.profile,
            definition_json, scenario_fingerprint,
        ))
        shock_rows.extend(
            (
                stress_scenario_run_id, scenario.scenario_id, parametric_id,
                str(factor["factor_id"]), int(factor["factor_ordinal"]), float(shock),
            )
            for factor, shock in zip(factors, shocks, strict=True)
        )
    connection.executemany(
        "INSERT INTO stress_scenario_definitions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        definition_rows,
    )
    connection.executemany(
        "INSERT INTO stress_scenario_factor_shocks VALUES (?, ?, ?, ?, ?, ?)",
        shock_rows,
    )

    coverage_rows = [
        (stress_scenario_run_id, parametric_id, *_coverage_fields(row))
        for row in coverage
    ]
    connection.executemany(
        "INSERT INTO stress_scenario_group_coverage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        coverage_rows,
    )

    base_fx = float(factors[-1]["base_value"])
    factor_ids = [str(row["factor_id"]) for row in factors]
    result_rows: list[tuple[object, ...]] = []
    result_map: dict[tuple[str, str, str, str], dict[str, object]] = {}
    result_fingerprint_rows: list[tuple[object, ...]] = []
    for scenario in definitions:
        shocks = shocks_by_scenario[scenario.scenario_id]
        shock_index = dict(zip(factor_ids, shocks, strict=True))
        for group in coverage:
            level = str(group["aggregation_level"])
            key = str(group["aggregation_key"])
            status = str(group["coverage_status"])
            fx_coefficient = sensitivities[(level, key, "EUR_CHF:CHF")]
            if status == "UNSUPPORTED_ACTIVE":
                base_eur = None
                delta_eur = None
            else:
                if fx_coefficient is None:
                    raise ControlFailure(
                        "group_sensitivity_reconciliation", f"Missing FX exposure for {(level, key)}",
                    )
                base_eur = float(fx_coefficient) / base_fx
                delta_eur = sum(
                    float(sensitivities[(level, key, factor_id)]) * shock_index[factor_id]
                    for factor_id in factor_ids[:-1]
                )
                if not math.isfinite(base_eur) or not math.isfinite(delta_eur):
                    raise ControlFailure(
                        "pnl_revaluation_reconciliation", f"Non-finite EUR P&L for {(level, key)}",
                    )
                if status in ("EXCLUDED_INACTIVE", "NO_ACTIVE_EXPOSURE") and (
                    base_eur != 0.0 or delta_eur != 0.0 or fx_coefficient != 0.0
                ):
                    raise ControlFailure(
                        "pnl_revaluation_reconciliation",
                        f"Inactive group has non-zero baseline or scenario P&L for {(level, key)}",
                    )

            for currency in ("EUR", "CHF"):
                if status == "UNSUPPORTED_ACTIVE":
                    fields: tuple[object, ...] = (None, None, None, None, None, None, None)
                    result_fp = None
                else:
                    q = shocks[-1]
                    base_exposure = base_eur if currency == "EUR" else base_eur * base_fx
                    commodity_pnl = delta_eur if currency == "EUR" else delta_eur * base_fx
                    fx_pnl = 0.0 if currency == "EUR" else float(fx_coefficient) * q
                    interaction = 0.0 if currency == "EUR" else delta_eur * base_fx * q
                    stressed_pnl = commodity_pnl + fx_pnl + interaction
                    if currency == "CHF":
                        exact_revaluation = (
                            (base_eur + delta_eur) * base_fx * (1.0 + q)
                            - base_eur * base_fx
                        )
                        if not _close(stressed_pnl, exact_revaluation, config):
                            raise ControlFailure(
                                "commodity_fx_interaction_reconciliation",
                                f"CHF revaluation differs for {scenario.scenario_id}/{level}/{key}",
                            )
                    if not all(math.isfinite(float(value)) for value in (
                        base_exposure, commodity_pnl, fx_pnl, interaction, stressed_pnl,
                    )):
                        raise ControlFailure(
                            "pnl_revaluation_reconciliation",
                            f"Non-finite stressed P&L for {scenario.scenario_id}/{level}/{key}/{currency}",
                        )
                    fields = (
                        float(base_exposure), float(commodity_pnl), float(fx_pnl),
                        float(interaction), float(stressed_pnl), float(-stressed_pnl), None,
                    )
                    result_fp = _result_fingerprint((
                        scenario.scenario_id, level, key, status, currency, *fields[:-1],
                    ))
                    fields = (*fields[:-1], result_fp)
                row = (
                    stress_scenario_run_id, scenario.scenario_id, parametric_id,
                    level, key, status, currency, *fields,
                )
                result_rows.append(row)
                result_map[(scenario.scenario_id, level, key, currency)] = {
                    "coverage_status": status,
                    "stressed_pnl": fields[4],
                    "result_fingerprint": result_fp,
                }
                result_fingerprint_rows.append(row[1:])
    connection.executemany(
        "INSERT INTO stress_scenario_pnl_results VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        result_rows,
    )
    passed.add("pnl_revaluation_reconciliation")
    passed.add("commodity_fx_interaction_reconciliation")
    observations["pnl_revaluation_reconciliation"] = "All supported EUR/CHF scenario amounts are finite"
    observations["commodity_fx_interaction_reconciliation"] = (
        "CHF scenario revaluation equals commodity + FX + interaction components"
    )

    aggregation_rows: list[tuple[object, ...]] = []
    portfolio_id = config.stage5d.stage5c.portfolio_id
    levels = ("BOOK", "COMMODITY", "MARKET", "DIRECTION", "CONTRACT_STATUS")
    for scenario in definitions:
        for level in levels:
            children = [row for row in coverage if row["aggregation_level"] == level]
            for currency in ("EUR", "CHF"):
                parent = result_map[(scenario.scenario_id, "PORTFOLIO", portfolio_id, currency)]
                measured_children = [
                    result_map[(scenario.scenario_id, level, str(row["aggregation_key"]), currency)]
                    for row in children
                    if row["coverage_status"] != "UNSUPPORTED_ACTIVE"
                ]
                omitted = sum(row["coverage_status"] == "UNSUPPORTED_ACTIVE" for row in children)
                parent_pnl = parent["stressed_pnl"]
                if parent_pnl is None:
                    if measured_children:
                        raise ControlFailure(
                            "aggregation_reconciliation",
                            f"Unsupported portfolio has measured {level}/{currency} children",
                        )
                    aggregation_rows.append((
                        stress_scenario_run_id, scenario.scenario_id, level, currency,
                        "NOT_APPLICABLE", 0, omitted, None, None, None, None,
                    ))
                    continue
                child_values = [float(row["stressed_pnl"]) for row in measured_children]
                child_sum = sum(child_values)
                residual = abs(child_sum - float(parent_pnl))
                tolerance = config.aggregation_absolute_tolerance + config.aggregation_relative_tolerance * max(
                    abs(child_sum), abs(float(parent_pnl)),
                )
                if residual > tolerance:
                    raise ControlFailure(
                        "aggregation_reconciliation",
                        f"{scenario.scenario_id}/{level}/{currency} residual={residual} exceeds {tolerance}",
                    )
                aggregation_rows.append((
                    stress_scenario_run_id, scenario.scenario_id, level, currency,
                    "PASS", len(measured_children), omitted, float(parent_pnl),
                    child_sum, residual, tolerance,
                ))
    connection.executemany(
        "INSERT INTO stress_scenario_aggregation_reconciliation VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        aggregation_rows,
    )
    passed.add("aggregation_reconciliation")
    observations["aggregation_reconciliation"] = "80 scenario/dimension/currency reconciliations pass"

    expected_calculation_counts = {
        table: count for table, count in EXPECTED_COUNTS.items()
        if table != "stress_scenario_control_results"
    }
    observed_counts = {
        table: int(connection.execute(
            f"SELECT COUNT(*) FROM {table} WHERE stress_scenario_run_id = ?",
            (stress_scenario_run_id,),
        ).fetchone()[0])
        for table in expected_calculation_counts
    }
    if observed_counts != expected_calculation_counts:
        raise ControlFailure("output_reconciliation", f"Stage 5G output counts differ: {observed_counts}")

    catalog_fingerprint = _hash_records(
        "STAGE5G-CATALOG-V1",
        {"catalog_version": config.catalog_version, "configuration_hash": config.configuration_hash},
        (
            (scenario.scenario_id, scenario_fingerprints[scenario.scenario_id])
            for scenario in definitions
        ),
    )
    inputs = _rows(
        connection,
        """SELECT dataset_name, record_count, content_fingerprint, presence_status
           FROM stress_scenario_inputs WHERE stress_scenario_run_id = ?
           ORDER BY dataset_name""",
        (stress_scenario_run_id,),
    )
    complete_fingerprint = _hash_records(
        "STAGE5G-COMPLETE-RUN-V1",
        {
            "configuration_hash": config.configuration_hash,
            "parametric_run_id": parametric_id,
            "valuation_run_id": source["valuation_run_id"],
            "exposure_run_id": source["exposure_run_id"],
            "replay_run_id": source["replay_run_id"],
            "historical_risk_run_id": source["historical_risk_run_id"],
            "inputs": [tuple(row.values()) for row in inputs],
            "catalog_fingerprint": catalog_fingerprint,
        },
        sorted(result_fingerprint_rows, key=lambda row: tuple(str(value) for value in row[:6])),
    )
    passed.add("output_reconciliation")
    observations["output_reconciliation"] = (
        f"Persisted calculation counts={observed_counts}; controls=13"
    )
    return {
        "catalog_fingerprint": catalog_fingerprint,
        "complete_run_fingerprint": complete_fingerprint,
    }


def run_stress_scenario_analysis(
    connection: sqlite3.Connection,
    stress_scenario_run_id: str,
    parametric_run_id: str,
    config: Stage5GConfig,
    *,
    rerun_version: int = 0,
    rerun_reason: str | None = None,
    completed_at: datetime | None = None,
) -> StressScenarioRunSummary:
    """Run Stage 5G atomically, retaining provenance and controls on controlled failure."""
    _validate_config(config)
    if any(
        not isinstance(value, str) or not value.strip()
        for value in (stress_scenario_run_id, parametric_run_id)
    ):
        raise ValueError("Stress scenario and parametric run IDs must be non-empty strings")
    if stress_scenario_run_id == parametric_run_id:
        raise ValueError("Stress scenario run ID must differ from the Stage 5D run ID")
    if isinstance(rerun_version, bool) or not isinstance(rerun_version, int) or rerun_version < 0:
        raise ValueError("rerun_version must be a non-negative integer")
    if rerun_version > 0 and (not isinstance(rerun_reason, str) or not rerun_reason.strip()):
        raise ValueError("An explicit rerun requires a reason")
    if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise ValueError("Stage 5G requires SQLite foreign key enforcement")
    if connection.in_transaction:
        raise ValueError("Stage 5G requires a connection without an active transaction")
    timestamp = completed_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    stamp = timestamp.isoformat()

    connection.execute("BEGIN IMMEDIATE")
    try:
        prior_success = connection.execute(
            """SELECT MAX(rerun_version) FROM stress_scenario_run_summary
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
            "valuation_run_id", "exposure_run_id", "replay_run_id", "historical_risk_run_id",
        )) if source else (None, None, None, None)
        if stress_scenario_run_id in (parametric_run_id, *lineage):
            raise ValueError("Stress scenario run ID must differ from every upstream run ID")
        try:
            connection.execute(
                """INSERT INTO stress_scenario_run_summary (
                    stress_scenario_run_id, requested_parametric_run_id, parametric_run_id,
                    valuation_run_id, exposure_run_id, replay_run_id, historical_risk_run_id,
                    configuration_version, catalog_version, configuration_hash,
                    configuration_snapshot, valuation_date, rerun_version, rerun_reason,
                    run_status, started_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'RUNNING', ?)""",
                (
                    stress_scenario_run_id, parametric_run_id,
                    parametric_run_id if source else None, *lineage,
                    config.configuration_version, config.catalog_version,
                    config.configuration_hash, config.configuration_snapshot,
                    config.stage5d.stage5c.valuation_date.isoformat(),
                    rerun_version, rerun_reason, stamp,
                ),
            )
        except sqlite3.IntegrityError as error:
            raise ValueError("Duplicate or invalid Stage 5G run identity or execution key") from error

        passed: set[str] = set()
        observations: dict[str, str] = {}
        calculation: dict[str, object] | None = None
        failure: ControlFailure | None = None
        try:
            captured = _capture_inputs(
                connection, stress_scenario_run_id, parametric_run_id, source, config,
            )
            if source is not None and all(
                row["presence_status"] == "PRESENT" for row in captured.values()
            ):
                passed.add("input_provenance_integrity")
                observations["input_provenance_integrity"] = "36 current source fingerprints match Stage 5D"
        except ControlFailure as error:
            failure = error

        if failure is None:
            connection.execute("SAVEPOINT stage5g_calculation")
            try:
                calculation = _calculate(
                    connection, stress_scenario_run_id, source, config, passed, observations,
                )
            except ControlFailure as error:
                failure = error
                connection.execute("ROLLBACK TO SAVEPOINT stage5g_calculation")
            finally:
                connection.execute("RELEASE SAVEPOINT stage5g_calculation")

        controls: list[tuple[object, ...]] = []
        failures = 0
        for name in BLOCKING_CONTROLS:
            ok = name in passed and (failure is None or failure.control != name)
            status = "PASS" if ok else "FAIL"
            observed = observations.get(name, "reconciled") if ok else (
                str(failure) if failure is not None and failure.control == name
                else "not evaluated because an earlier control failed"
            )
            controls.append((
                stress_scenario_run_id, name, "BLOCKING", status,
                CONTROL_EXPECTATIONS[name], observed, None if ok else observed, stamp,
            ))
            failures += int(not ok)
        connection.executemany(
            "INSERT INTO stress_scenario_control_results VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            controls,
        )

        status = "FAILED" if failure is not None else "SUCCESS"
        coverage_status = "FAILED" if failure is not None else str(source["coverage_status"])
        if calculation is None:
            summary_values = (
                status, coverage_status, stamp, failures, 0, 0, 0, 0, 0, 0,
                None, None, stress_scenario_run_id,
            )
        else:
            summary_values = (
                status, coverage_status, stamp, 0, 8, 776, 18, 288, 80, 1,
                calculation["catalog_fingerprint"],
                calculation["complete_run_fingerprint"], stress_scenario_run_id,
            )
        connection.execute(
            """UPDATE stress_scenario_run_summary SET run_status = ?, coverage_status = ?,
               completed_at = ?, blocking_control_count = ?, scenario_count = ?,
               factor_shock_count = ?, aggregation_group_count = ?, result_count = ?,
               aggregation_reconciliation_count = ?, is_reconciled = ?,
               catalog_fingerprint = ?, complete_run_fingerprint = ?
               WHERE stress_scenario_run_id = ?""",
            summary_values,
        )
        reconciliation = connection.execute(
            """SELECT counts_reconcile FROM stress_scenario_run_reconciliation
               WHERE stress_scenario_run_id = ?""",
            (stress_scenario_run_id,),
        ).fetchone()
        if reconciliation is None or reconciliation[0] != 1:
            raise ValueError("Persisted Stage 5G run does not reconcile")
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    return StressScenarioRunSummary(
        stress_scenario_run_id, status, coverage_status, failures, calculation is not None,
    )
