"""One-business-day EWMA factor covariance and covered group volatility."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import sqlite3
from typing import Sequence

import numpy as np
from numpy.typing import NDArray

from commodity_analytics.parametric_controls import (
    DATASETS, MARKET_DATASETS, ControlFailure, fingerprint, require, source_rows,
)
from commodity_analytics.parametric_risk import (
    _factor_panel, _one, _rows, _sensitivities, _source_id,
    calculate_parametric_var_es, sample_covariance,
)
from commodity_analytics.pnl_controls import PnlReplayInputs, collect_pnl_preflight
from commodity_analytics.pnl_replay import _input_provenance
from commodity_analytics.risk_controls import collect_historical_risk_inputs
from commodity_analytics.stage5d_config import Stage5DConfig
from commodity_analytics.stage5e_config import Stage5EConfig
from commodity_analytics.volatility_controls import (
    CONTROL_EXPECTATIONS, CONTROL_NAMES, INPUT_DATASETS, PARAMETRIC_DATASETS, REQUIRED_UPSTREAM_DATASETS,
)
from commodity_analytics.volatility_models import VolatilityForecastRunSummary


def ewma_covariance(
    returns: NDArray[np.float64], decay: float = 0.94,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Return oldest-to-newest normalized weights and the zero-mean covariance."""
    data = np.asarray(returns, dtype=np.float64)
    if (
        data.ndim != 2 or data.shape[0] < 1 or data.shape[1] < 1
        or not np.isfinite(data).all() or isinstance(decay, bool)
        or not isinstance(decay, (int, float)) or not math.isfinite(decay)
        or not 0 < decay < 1
    ):
        raise ValueError("Invalid EWMA return panel or decay")
    weights = (1 - decay) * decay ** np.arange(len(data) - 1, -1, -1, dtype=np.float64)
    weights /= -math.expm1(len(data) * math.log(decay))
    covariance = (data * weights[:, None]).T @ data
    if not np.isfinite(weights).all() or not np.isfinite(covariance).all():
        raise ValueError("EWMA weights or covariance are non-finite")
    return weights, covariance


def _validate_config(config: Stage5EConfig) -> None:
    expected = {
        "stage": "5E", "configuration_version": "stage5e-1.0",
        "forecast_policy": {
            "method": "ZERO_MEAN_NORMALIZED_EWMA", "lambda": 0.94,
            "forecast_horizon": 1, "forecast_horizon_unit": "BUSINESS_DAY",
            "weight_tolerance": 1e-12, "estimator_absolute_tolerance": 1e-14,
            "estimator_relative_tolerance": 1e-10, "matrix_tolerance": 1e-12,
        },
    }
    try:
        snapshot = json.loads(config.configuration_snapshot)
    except (ValueError, TypeError) as error:
        raise ValueError("Invalid Stage 5E configuration snapshot") from error
    if (
        snapshot != expected
        or not isinstance(snapshot, dict)
        or not isinstance(snapshot.get("forecast_policy"), dict)
        or any(type(snapshot["forecast_policy"].get(key)) is not type(value)
               for key, value in expected["forecast_policy"].items())
        or config.configuration_snapshot != json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
        or config.configuration_version != "stage5e-1.0"
        or hashlib.sha256(config.configuration_snapshot.encode("utf-8")).hexdigest()
        != config.configuration_hash
        or isinstance(config.decay, bool) or config.decay != 0.94
        or config.weight_tolerance != 1e-12
        or config.estimator_absolute_tolerance != 1e-14
        or config.estimator_relative_tolerance != 1e-10
        or config.matrix_tolerance != 1e-12
    ):
        raise ValueError("Invalid Stage 5E configuration")
    d, b, c = config.stage5d, config.stage5d.stage5b, config.stage5d.stage5c
    if (
        d.configuration_version != "stage5d-1.0" or len(d.configuration_hash) != 64
        or (d.absolute_tolerance, d.relative_tolerance, d.matrix_tolerance) != (1e-9, 1e-10, 1e-12)
        or b.stage != "5B" or b.configuration_version != "stage5b-1.0"
        or b.scenario_method != "HISTORICAL_TENOR_SIMPLE_RETURN"
        or b.curve_mapping != "CURVE_RANK" or b.fx_method != "PAIRED_SIMPLE_RETURN"
        or b.valuation_method != "UNDISCOUNTED_FORWARD_MARK" or b.fx_quote_convention != "CHF_PER_EUR"
        or b.energy_unit != "MWh" or b.commodity_price_unit != "EUR/MWh"
        or b.expected_scenarios != 782 or b.expected_business_dates != 783
        or b.markets != ("APN", "APS", "HGG", "AGH") or b.forward_ranks != 24
        or c.stage != "5C" or c.configuration_version != "stage5c-1.0"
        or c.coverage_policy_version != "stage5c-coverage-1.0"
        or c.confidence_levels != (0.95, 0.99) or c.currencies != ("EUR", "CHF")
        or c.reporting_currency != "CHF" or c.portfolio_id != b.portfolio_id
        or c.valuation_date != b.valuation_date
        or c.historical_start_date != b.historical_start_date
        or c.historical_end_date != b.historical_end_date
        or c.expected_scenarios != 782 or c.expected_aggregation_groups != 18
    ):
        raise ValueError("Invalid Stage 5D configuration for Stage 5E")


def _parametric_fingerprint(
    connection: sqlite3.Connection, dataset: str, parametric_id: str,
) -> tuple[int, str]:
    columns = connection.execute(f"PRAGMA table_info({dataset})").fetchall()
    key = [row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]]
    if not key:
        raise ValueError(f"Dataset {dataset} has no primary key")
    rows = connection.execute(
        f"SELECT * FROM {dataset} WHERE parametric_run_id = ? ORDER BY {', '.join(key)}",
        (parametric_id,),
    )
    return fingerprint(iter(rows))


def _capture_inputs(
    connection: sqlite3.Connection, run_id: str, parametric_id: str,
    source: dict[str, object] | None, config: Stage5EConfig,
) -> None:
    ids = tuple(str(source[key]) for key in (
        "valuation_run_id", "exposure_run_id", "replay_run_id", "historical_risk_run_id",
    )) if source and all(source[key] is not None for key in (
        "valuation_run_id", "exposure_run_id", "replay_run_id", "historical_risk_run_id",
    )) else None
    start = config.stage5d.stage5c.historical_start_date.isoformat()
    end = config.stage5d.stage5c.historical_end_date.isoformat()
    portfolio = config.stage5d.stage5c.portfolio_id
    records = []
    for dataset in DATASETS:
        if ids is None:
            records.append((run_id, dataset, None, "source unavailable", None, None, None, None,
                            None, None, "NOT_EVALUATED"))
            continue
        source_id = _source_id(dataset, ids)
        columns = [row[1] for row in connection.execute(f"PRAGMA table_info({dataset})")]
        version_columns = [columns.index(name) for name in (
            "generator_version", "policy_version", "configuration_version", "source_version",
            "calendar_version", "coverage_policy_version",
        ) if name in columns]
        seed_column = columns.index("seed_id") if "seed_id" in columns else None
        versions: set[str] = set()
        seeds: set[int] = set()

        def capture():
            for row in source_rows(connection, dataset, source_id, start, end, portfolio):
                versions.update(str(row[index]) for index in version_columns if row[index] is not None)
                if seed_column is not None and row[seed_column] is not None:
                    seeds.add(int(row[seed_column]))
                yield row

        count, digest = fingerprint(capture())
        owner_table, owner_column = (
            ("historical_risk_run_summary", "policy_version") if dataset.startswith("historical_risk")
            else ("pnl_run_summary", "policy_version") if dataset.startswith("pnl_") or dataset == "contract_pnl_results"
            else ("exposure_run_summary", "policy_version") if dataset.startswith("exposure_") or dataset == "contract_exposures"
            else ("valuation_runs", "configuration_version") if dataset.startswith("valuation_") or dataset in ("run_manifest", "validation_results")
            else (None, None)
        )
        owner = connection.execute(
            f"SELECT {owner_column} FROM {owner_table} WHERE run_id = ?", (source_id,),
        ).fetchone() if owner_table else None
        version = ",".join(sorted(versions)) if versions else str(owner[0]) if owner else "UNVERSIONED"
        historical = dataset in MARKET_DATASETS or dataset.startswith(("pnl_", "historical_risk")) or dataset == "contract_pnl_results"
        first = start if historical else config.stage5d.stage5c.valuation_date.isoformat()
        last = end if historical else config.stage5d.stage5c.valuation_date.isoformat()
        if dataset == "contracts":
            recorded_id, scope = None, f"portfolio_id={portfolio}"
        elif dataset in MARKET_DATASETS:
            recorded_id = None
            scope = "all markets" if dataset == "markets" else f"window={start}..{end}"
        else:
            recorded_id, scope = source_id, f"run_id={source_id}"
        if dataset == "markets":
            first = last = None
        missing = count == 0 and dataset in REQUIRED_UPSTREAM_DATASETS
        records.append((run_id, dataset, recorded_id, scope, first, last, version,
                        next(iter(seeds)) if len(seeds) == 1 else None,
                        None if missing else count, None if missing else digest,
                        "MISSING" if missing else "PRESENT"))
    for dataset in PARAMETRIC_DATASETS:
        count, digest = _parametric_fingerprint(connection, dataset, parametric_id)
        records.append((run_id, dataset, parametric_id, f"parametric_run_id={parametric_id}",
                        None, None, "stage5d-1.0", None,
                        count if count else None, digest if count else None,
                        "PRESENT" if count else "MISSING"))
    connection.executemany(
        "INSERT INTO volatility_forecast_inputs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", records,
    )


def _check_provenance(connection: sqlite3.Connection, run_id: str, parametric_id: str) -> None:
    current = {
        str(row["dataset_name"]): row for row in _rows(
            connection, "SELECT * FROM volatility_forecast_inputs WHERE volatility_run_id = ?", (run_id,),
        )
    }
    original = {
        str(row["dataset_name"]): row for row in _rows(
            connection, "SELECT * FROM parametric_risk_inputs WHERE parametric_run_id = ?", (parametric_id,),
        )
    }
    require(set(current) == set(INPUT_DATASETS) and set(original) == set(DATASETS),
            "input_provenance_integrity", "Missing or unexpected provenance datasets")
    for name in INPUT_DATASETS:
        row = current[name]
        require(row["presence_status"] == "PRESENT", "input_provenance_integrity",
                f"Input {name} is missing or not evaluated")
        if name in original:
            prior = original[name]
            require(prior["presence_status"] == "PRESENT"
                    and all(row[field] == prior[field] for field in (
                        "source_run_id", "selection_scope", "start_date", "end_date",
                        "source_version", "seed_id", "record_count", "content_fingerprint",
                    )),
                    "input_provenance_integrity", f"Stage 5D upstream input changed: {name}")
    prior_rows = _rows(
        connection,
        """SELECT i.* FROM volatility_forecast_inputs i
           JOIN volatility_forecast_run_summary s USING (volatility_run_id)
           WHERE s.parametric_run_id = ? AND s.run_status = 'SUCCESS'""",
        (parametric_id,),
    )
    for prior in prior_rows:
        row = current.get(str(prior["dataset_name"]))
        require(row is not None and row["presence_status"] == prior["presence_status"]
                and row["record_count"] == prior["record_count"]
                and row["content_fingerprint"] == prior["content_fingerprint"],
                "input_provenance_integrity",
                f"Input changed since a successful forecast: {prior['dataset_name']}")


def _check_source_inputs(
    connection: sqlite3.Connection, ids: tuple[str, str, str, str], config: Stage5DConfig,
) -> tuple[PnlReplayInputs, tuple[dict[str, object], ...]]:
    valuation, exposure, replay, historical = ids
    require(len(set(ids)) == 1, "source_run_eligibility", "Upstream run identities differ")
    inputs = collect_pnl_preflight(connection, valuation, config.stage5b)
    require(all(control["status"] == "PASS" for control in inputs.controls),
            "source_run_eligibility", "Valuation or exposure preflight failed")
    run = inputs.valuation_run
    require(run is not None and run["portfolio_id"] == config.stage5c.portfolio_id
            and run["valuation_date"] == config.stage5c.valuation_date.isoformat()
            and run["reporting_currency"] == "CHF",
            "source_run_eligibility", "Portfolio, date, or reporting currency differs")
    replay_summary = _one(connection, "SELECT * FROM pnl_run_summary WHERE run_id = ?", (replay,))
    historical_summary = _one(connection, "SELECT * FROM historical_risk_run_summary WHERE run_id = ?", (historical,))
    require(replay_summary is not None and historical_summary is not None
            and replay_summary["coverage_status"] in ("FULL", "PARTIAL")
            and historical_summary["coverage_status"] == replay_summary["coverage_status"]
            and replay_summary["policy_version"] == "stage5b-1.0"
            and historical_summary["policy_version"] == "stage5c-1.0"
            and replay_summary["is_reconciled"] == 1 and historical_summary["is_reconciled"] == 1,
            "source_run_eligibility", "Stage 5B or 5C source is missing, failed, or unreconciled")
    risk_inputs = collect_historical_risk_inputs(connection, historical, config.stage5c)
    require(all(risk_inputs.control_passed.values()) and risk_inputs.group_coverage_reconciles,
            "source_coverage_reconciliation", "Historical input or coverage controls failed")
    coverage = _rows(connection, """SELECT * FROM historical_risk_group_coverage
        WHERE run_id = ? ORDER BY aggregation_level, aggregation_key""", (historical,))
    require(len(coverage) == 18 and all(row["coverage_status"] != "BLOCKED" for row in coverage),
            "source_coverage_reconciliation", "Expected 18 non-blocked coverage groups")
    fields = ("aggregation_level", "aggregation_key", "coverage_status", "member_contract_count",
              "active_risk_bearing_count", "valued_active_count", "unsupported_active_count",
              "blocked_active_count", "excluded_inactive_count", "out_of_scope_valued_count")
    expected_coverage = sorted(risk_inputs.group_coverage, key=lambda x: (x.aggregation_level, x.aggregation_key))
    require(len(expected_coverage) == len(coverage)
            and all(row["coverage_policy_version"] == "stage5c-coverage-1.0"
                    and all(row[name] == getattr(expected, name) for name in fields)
                    for row, expected in zip(coverage, expected_coverage, strict=True)),
            "source_coverage_reconciliation", "Historical coverage differs from source membership")
    replay_provenance = _rows(connection, "SELECT * FROM pnl_run_inputs WHERE run_id = ?", (replay,))
    expected_replay = _input_provenance(replay, config.stage5b, inputs)
    historical_provenance = _rows(connection, "SELECT * FROM historical_risk_inputs WHERE run_id = ?", (historical,))
    require({str(row["dataset_name"]): dict(row) for row in replay_provenance}
            == {str(row["dataset_name"]): dict(row) for row in expected_replay}
            and {str(row["dataset_name"]): dict(row) for row in historical_provenance}
            == {str(row["dataset_name"]): dict(row) for row in risk_inputs.inputs},
            "input_provenance_integrity", "Stage 5B or 5C provenance differs")
    return inputs, coverage


def _check_factor_and_sample(
    connection: sqlite3.Connection, parametric_id: str, factors: list[str],
    panel: NDArray[np.float64], inputs: PnlReplayInputs, fx: float, config: Stage5EConfig,
) -> NDArray[np.float64]:
    means, sample = sample_covariance(panel)
    rows = _rows(connection,
                 "SELECT * FROM parametric_risk_factors WHERE parametric_run_id = ? ORDER BY factor_ordinal",
                 (parametric_id,))
    prices = {
        f'{row["market_id"]}:{row["curve_rank"]}': float(row["forward_price_eur_mwh"])
        for row in inputs.forward_curves
        if row["valuation_date"] == config.stage5d.stage5c.valuation_date.isoformat()
    }
    require(len(rows) == len(factors), "factor_identity_reconciliation", "Wrong Stage 5D factor count")
    for index, (row, factor) in enumerate(zip(rows, factors, strict=True)):
        market, rank = factor.split(":") if factor != "EUR_CHF" else (None, None)
        expected_base = prices[factor] if market is not None else fx
        require(
            row["factor_id"] == factor and row["factor_ordinal"] == index + 1
            and row["factor_type"] == ("COMMODITY" if market is not None else "FX")
            and row["market_id"] == market and row["curve_rank"] == (int(rank) if rank else None)
            and math.isclose(float(row["base_value"]), expected_base, rel_tol=1e-10, abs_tol=1e-9)
            and math.isclose(float(row["mean_return"]), float(means[index]), rel_tol=1e-10, abs_tol=1e-14),
            "factor_identity_reconciliation", f"Stage 5D factor differs: {factor}",
        )
    covariances = _rows(connection, """SELECT * FROM parametric_factor_covariance
        WHERE parametric_run_id = ? ORDER BY factor_ordinal_1, factor_ordinal_2""", (parametric_id,))
    require(len(covariances) == 4753, "factor_identity_reconciliation", "Wrong Stage 5D covariance count")
    expected_pairs = ((i, j) for i in range(97) for j in range(i, 97))
    stored_sample = np.empty_like(sample)
    for row, (i, j) in zip(covariances, expected_pairs, strict=True):
        require(row["factor_ordinal_1"] == i + 1 and row["factor_ordinal_2"] == j + 1
                and math.isclose(float(row["covariance"]), float(sample[i, j]),
                                 rel_tol=1e-10, abs_tol=1e-14),
                "factor_identity_reconciliation", f"Stage 5D covariance differs at {i + 1},{j + 1}")
        stored_sample[i, j] = stored_sample[j, i] = float(row["covariance"])
    return stored_sample


def _check_sensitivities_and_baselines(
    connection: sqlite3.Connection, parametric_id: str, coverage: Sequence[dict[str, object]],
    factors: list[str], eur: NDArray[np.float64], chf: NDArray[np.float64],
    quantities: NDArray[np.float64], sample: NDArray[np.float64],
) -> dict[tuple[str, str, str], tuple[float | None, float | None]]:
    rows = _rows(connection, """SELECT * FROM parametric_group_sensitivities
        WHERE parametric_run_id = ? ORDER BY aggregation_level, aggregation_key, factor_id""", (parametric_id,))
    indexed = {(str(row["aggregation_level"]), str(row["aggregation_key"]), str(row["factor_id"])): row
               for row in rows}
    require(len(indexed) == len(coverage) * len(factors), "group_sensitivity_reconciliation",
            "Stage 5D sensitivity count differs")
    baselines: dict[tuple[str, str, str], tuple[float | None, float | None]] = {}
    for group, coverage_row in enumerate(coverage):
        level, key, status = (str(coverage_row[name]) for name in (
            "aggregation_level", "aggregation_key", "coverage_status",
        ))
        for i, factor in enumerate(factors):
            row = indexed.get((level, key, factor))
            require(row is not None and row["coverage_status"] == status,
                    "group_sensitivity_reconciliation", f"Missing sensitivity {level}:{key}:{factor}")
            expected = (None, None, None) if status == "UNSUPPORTED_ACTIVE" else (
                None if factor == "EUR_CHF" else float(quantities[group, i]),
                float(eur[group, i]), float(chf[group, i]),
            )
            for name, value in zip(("signed_mwh", "coefficient_eur", "coefficient_chf"), expected, strict=True):
                actual = row[name]
                require((actual is None if value is None else actual is not None
                         and math.isclose(float(actual), value, rel_tol=1e-10, abs_tol=1e-9)),
                        "group_sensitivity_reconciliation", f"Invalid {name} for {level}:{key}:{factor}")
            if status != "UNSUPPORTED_ACTIVE":
                eur[group, i] = float(row["coefficient_eur"])
                chf[group, i] = float(row["coefficient_chf"])
        for currency, vector in (("EUR", eur[group]), ("CHF", chf[group])):
            risk_rows = _rows(connection, """SELECT * FROM parametric_var_es WHERE parametric_run_id = ?
                AND aggregation_level = ? AND aggregation_key = ? AND currency = ?
                ORDER BY confidence_level""", (parametric_id, level, key, currency))
            require(len(risk_rows) == 2, "group_sensitivity_reconciliation", "Missing Stage 5D risk baseline")
            if status == "UNSUPPORTED_ACTIVE":
                require(all(row["variance"] is None and row["standard_deviation"] is None for row in risk_rows),
                        "group_sensitivity_reconciliation", "Unsupported baseline is numeric")
                baselines[(level, key, currency)] = (None, None)
                continue
            variance, sigma, _, _ = calculate_parametric_var_es(vector, sample, 0.95)
            for row, confidence in zip(risk_rows, (0.95, 0.99), strict=True):
                require(row["confidence_level"] == confidence and row["coverage_status"] == status
                        and row["variance"] is not None and row["standard_deviation"] is not None
                        and math.isclose(float(row["variance"]), variance, rel_tol=1e-10, abs_tol=1e-9)
                        and math.isclose(float(row["standard_deviation"]), sigma, rel_tol=1e-10, abs_tol=1e-9),
                        "group_sensitivity_reconciliation", f"Invalid sample baseline for {level}:{key}:{currency}")
            baselines[(level, key, currency)] = (float(risk_rows[0]["variance"]),
                                                   float(risk_rows[0]["standard_deviation"]))
    return baselines


def _calculate(
    connection: sqlite3.Connection, run_id: str, source: dict[str, object], config: Stage5EConfig,
    passed: set[str], observations: dict[str, str],
) -> tuple[float, float]:
    parametric_id = str(source["parametric_run_id"])
    ids = tuple(str(source[name]) for name in (
        "valuation_run_id", "exposure_run_id", "replay_run_id", "historical_risk_run_id",
    ))
    require(source["run_status"] == "SUCCESS" and source["is_reconciled"] == 1
            and source["coverage_status"] in ("FULL", "PARTIAL")
            and source["configuration_hash"] == config.stage5d.configuration_hash,
            "source_run_eligibility", "Stage 5D run is not successful, reconciled, or configuration-matched")
    reconciliation = _one(connection, "SELECT * FROM parametric_risk_run_reconciliation WHERE parametric_run_id = ?",
                          (parametric_id,))
    require(reconciliation is not None and reconciliation["is_reconciled"] == 1,
            "source_run_eligibility", "Stage 5D output counts or controls do not reconcile")
    passed.add("source_run_eligibility")
    observations["source_run_eligibility"] = f"parametric={parametric_id}, upstream={ids}"
    _check_provenance(connection, run_id, parametric_id)
    passed.add("input_provenance_integrity")
    observations["input_provenance_integrity"] = "36 snapshots match source provenance and earlier successful forecasts"
    try:
        inputs, coverage = _check_source_inputs(connection, ids, config.stage5d)
        factors, panel, scenarios = _factor_panel(connection, ids[2], inputs, config.stage5d)
        eur, chf, quantities, fx, _ = _sensitivities(
            connection, inputs, coverage, factors, config.stage5d,
        )
    except ControlFailure as error:
        mapping = {
            "source_run_eligibility": "source_run_eligibility",
            "source_coverage_reconciliation": "source_coverage_reconciliation",
            "input_provenance_integrity": "input_provenance_integrity",
            "scenario_factor_panel": "factor_return_integrity",
            "base_market_mapping": "factor_identity_reconciliation",
            "valuation_exposure_reconciliation": "group_sensitivity_reconciliation",
            "sensitivity_reconciliation": "group_sensitivity_reconciliation",
        }
        raise ControlFailure(mapping.get(error.control, "source_run_eligibility"), str(error)) from error
    passed.update(("source_coverage_reconciliation", "factor_return_integrity"))
    observations["source_coverage_reconciliation"] = f"{len(coverage)} reconciled historical coverage groups"
    observations["factor_return_integrity"] = f"{panel.shape[0]} observations, {panel.shape[1]} factors"
    as_of = config.stage5d.stage5c.valuation_date.isoformat()
    require(source["valuation_date"] == as_of and scenarios[-1]["scenario_date"] == as_of,
            "scenario_date_completeness", "Latest scenario date must equal valuation date")
    passed.add("scenario_date_completeness")
    observations["scenario_date_completeness"] = (
        f"{len(scenarios)} scenarios, first={scenarios[0]['previous_date']}, latest={as_of}"
    )
    stage5d_coverage = _rows(connection, """SELECT * FROM parametric_risk_group_coverage
        WHERE parametric_run_id = ? ORDER BY aggregation_level, aggregation_key""", (parametric_id,))
    fields = ("aggregation_level", "aggregation_key", "coverage_status", "coverage_policy_version",
              "member_contract_count", "active_risk_bearing_count", "valued_active_count",
              "unsupported_active_count", "blocked_active_count", "excluded_inactive_count",
              "out_of_scope_valued_count")
    require(len(stage5d_coverage) == len(coverage) == 18
            and all(all(left[name] == right[name] for name in fields)
                    for left, right in zip(stage5d_coverage, coverage, strict=True)),
            "group_coverage_reconciliation", "Stage 5D coverage differs from Stage 5C.1")
    passed.add("group_coverage_reconciliation")
    observations["group_coverage_reconciliation"] = "18 Stage 5D groups match Stage 5C.1"
    sample = _check_factor_and_sample(connection, parametric_id, factors, panel, inputs, fx, config)
    passed.add("factor_identity_reconciliation")
    observations["factor_identity_reconciliation"] = "97 factors and 4753 sample covariance entries"
    baselines = _check_sensitivities_and_baselines(
        connection, parametric_id, coverage, factors, eur, chf, quantities, sample,
    )
    passed.add("group_sensitivity_reconciliation")
    observations["group_sensitivity_reconciliation"] = "1746 factor/group sensitivity rows and 36 sample baselines"
    try:
        weights, covariance = ewma_covariance(panel, config.decay)
    except ValueError as error:
        raise ControlFailure("ewma_estimator_reconciliation", str(error)) from error
    require(abs(float(weights.sum()) - 1) <= config.weight_tolerance
            and np.all(weights > 0) and np.all(np.diff(weights) > 0),
            "ewma_weight_reconciliation", "EWMA weights do not normalize or increase chronologically")
    passed.add("ewma_weight_reconciliation")
    accumulator = np.zeros_like(covariance)
    normalizer = 0.0
    for row in panel:
        accumulator = config.decay * accumulator + (1 - config.decay) * np.outer(row, row)
        normalizer = config.decay * normalizer + (1 - config.decay)
    recursive = accumulator / normalizer
    require(np.allclose(covariance, recursive, rtol=config.estimator_relative_tolerance,
                        atol=config.estimator_absolute_tolerance),
            "ewma_estimator_reconciliation", "Direct EWMA differs from normalized recursion")
    passed.add("ewma_estimator_reconciliation")
    observations["ewma_estimator_reconciliation"] = f"maximum absolute difference={np.max(np.abs(covariance - recursive))}"
    try:
        eigenvalues = np.linalg.eigvalsh(covariance)
        scale = max(1.0, float(np.linalg.norm(covariance, ord=2)))
    except np.linalg.LinAlgError as error:
        raise ControlFailure("covariance_psd_integrity", str(error)) from error
    tolerance = config.matrix_tolerance * scale
    require(np.isfinite(eigenvalues).all() and np.isfinite(covariance).all()
            and np.all(np.diag(covariance) >= 0)
            and np.allclose(covariance, covariance.T, rtol=0, atol=tolerance)
            and float(eigenvalues[0]) >= -tolerance,
            "covariance_psd_integrity", "EWMA covariance is non-finite, asymmetric, or materially non-PSD")
    passed.add("covariance_psd_integrity")
    volatility = np.sqrt(np.diag(covariance))
    require(np.isfinite(volatility).all(), "factor_volatility_reconciliation", "Invalid factor volatility")
    passed.add("factor_volatility_reconciliation")
    observations["factor_volatility_reconciliation"] = "97 factor volatilities calculated from the diagonal"
    connection.executemany(
        "INSERT INTO volatility_forecast_weights VALUES (?, ?, ?, ?, ?, ?)",
        ((run_id, ids[2], row["scenario_index"], row["previous_date"], row["scenario_date"], float(weight))
         for row, weight in zip(scenarios, weights, strict=True)),
    )
    factor_records = []
    for i, factor in enumerate(factors):
        market, rank = factor.split(":") if factor != "EUR_CHF" else (None, None)
        factor_records.append((run_id, parametric_id, factor, i + 1,
                               "COMMODITY" if market is not None else "FX", market,
                               int(rank) if rank is not None else None,
                               float(covariance[i, i]), float(volatility[i])))
    connection.executemany("INSERT INTO volatility_forecast_factors VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           factor_records)
    connection.executemany(
        "INSERT INTO volatility_forecast_covariance VALUES (?, ?, ?, ?, ?)",
        ((run_id, i + 1, j + 1, float(covariance[i, j]), float(sample[i, j]))
         for i in range(97) for j in range(i, 97)),
    )
    clamped = 0
    group_outputs = []
    for group, row in enumerate(coverage):
        level, key, status = (str(row[name]) for name in ("aggregation_level", "aggregation_key", "coverage_status"))
        connection.execute(
            "INSERT INTO volatility_forecast_group_coverage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, parametric_id, *(row[name] for name in fields)),
        )
        for currency, vector in (("EUR", eur[group]), ("CHF", chf[group])):
            baseline = baselines[(level, key, currency)]
            if status == "UNSUPPORTED_ACTIVE":
                values = (None, None, *baseline)
            else:
                terms = vector[:, None] * covariance * vector[None, :]
                variance = float(terms.sum())
                limit = config.matrix_tolerance * max(1.0, float(np.abs(terms).sum()))
                require(math.isfinite(variance) and variance >= -limit,
                        "group_volatility_reconciliation", f"Invalid variance for {level}:{key}:{currency}")
                if variance < 0:
                    clamped += 1
                    variance = 0.0
                projected = panel @ vector
                direct = float(np.dot(weights, projected * projected))
                require(math.isclose(variance, direct, rel_tol=1e-10, abs_tol=1e-9),
                        "group_volatility_reconciliation", f"Group variance mismatch for {level}:{key}:{currency}")
                values = (variance, math.sqrt(variance), *baseline)
            connection.execute(
                "INSERT INTO volatility_forecast_group_volatility VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, level, key, status, currency, *values),
            )
            group_outputs.append((level, key, status, currency, *values))
    passed.add("group_volatility_reconciliation")
    observations["group_volatility_reconciliation"] = f"36 group/currency rows; tiny variance clamps={clamped}"
    counts = tuple(connection.execute(f"SELECT COUNT(*) FROM {table} WHERE volatility_run_id = ?", (run_id,)).fetchone()[0]
                   for table in ("volatility_forecast_inputs", "volatility_forecast_weights",
                                 "volatility_forecast_factors", "volatility_forecast_covariance",
                                 "volatility_forecast_group_coverage", "volatility_forecast_group_volatility"))
    require(counts == (36, 782, 97, 4753, 18, 36), "output_reconciliation", f"Output counts differ: {counts}")
    stored_weights = connection.execute(
        """SELECT scenario_index, previous_date, scenario_date, weight FROM volatility_forecast_weights
           WHERE volatility_run_id = ? ORDER BY scenario_index""", (run_id,),
    ).fetchall()
    expected_weights = [(row["scenario_index"], row["previous_date"], row["scenario_date"], float(weight))
                        for row, weight in zip(scenarios, weights, strict=True)]
    stored_factors = connection.execute(
        """SELECT factor_id, factor_ordinal, factor_type, market_id, curve_rank,
                  forecast_variance, forecast_volatility FROM volatility_forecast_factors
           WHERE volatility_run_id = ? ORDER BY factor_ordinal""", (run_id,),
    ).fetchall()
    stored_covariance = connection.execute(
        """SELECT factor_ordinal_1, factor_ordinal_2, forecast_covariance, sample_covariance
           FROM volatility_forecast_covariance WHERE volatility_run_id = ?
           ORDER BY factor_ordinal_1, factor_ordinal_2""", (run_id,),
    ).fetchall()
    expected_covariance = [(i + 1, j + 1, float(covariance[i, j]), float(sample[i, j]))
                           for i in range(97) for j in range(i, 97)]
    stored_groups = connection.execute(
        """SELECT aggregation_level, aggregation_key, coverage_status, currency, forecast_variance,
                  forecast_volatility, sample_variance, sample_volatility
           FROM volatility_forecast_group_volatility WHERE volatility_run_id = ?
           ORDER BY aggregation_level, aggregation_key, currency""", (run_id,),
    ).fetchall()
    require(stored_weights == expected_weights and stored_factors == [row[2:] for row in factor_records]
            and stored_covariance == expected_covariance
            and stored_groups == sorted(group_outputs, key=lambda row: (row[0], row[1], row[3])),
            "output_reconciliation", "Persisted forecast values differ from calculated values")
    for name in PARAMETRIC_DATASETS:
        count, digest = _parametric_fingerprint(connection, name, parametric_id)
        captured = _one(connection, """SELECT record_count, content_fingerprint FROM volatility_forecast_inputs
            WHERE volatility_run_id = ? AND dataset_name = ?""", (run_id, name))
        require(captured is not None and (count, digest) == (captured["record_count"], captured["content_fingerprint"]),
                "input_provenance_integrity", f"Stage 5D changed during calculation: {name}")
    passed.add("output_reconciliation")
    observations["output_reconciliation"] = f"inputs, weights, factors, covariances, groups, results={counts}"
    observations["covariance_psd_integrity"] = f"minimum eigenvalue={eigenvalues[0]}, tolerance={tolerance}"
    observations["ewma_weight_reconciliation"] = f"sum={weights.sum()}, newest={weights[-1]}"
    return float(eigenvalues[0]), tolerance


def run_volatility_forecast(
    connection: sqlite3.Connection, volatility_run_id: str, parametric_run_id: str,
    config: Stage5EConfig, *, rerun_version: int = 0, rerun_reason: str | None = None,
    completed_at: datetime | None = None,
) -> VolatilityForecastRunSummary:
    """Run and commit Stage 5E using a single SQLite write transaction."""
    _validate_config(config)
    if any(not isinstance(value, str) or not value.strip() for value in (volatility_run_id, parametric_run_id)):
        raise ValueError("Forecast and parametric run IDs must be non-empty strings")
    if volatility_run_id == parametric_run_id:
        raise ValueError("Forecast run ID must differ from the Stage 5D run ID")
    if isinstance(rerun_version, bool) or not isinstance(rerun_version, int) or rerun_version < 0:
        raise ValueError("rerun_version must be a non-negative integer")
    if rerun_version > 0 and (not isinstance(rerun_reason, str) or not rerun_reason.strip()):
        raise ValueError("An explicit rerun requires a reason")
    if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise ValueError("Stage 5E requires SQLite foreign key enforcement")
    if connection.in_transaction:
        raise ValueError("Stage 5E requires a connection without an active transaction")
    timestamp = completed_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    stamp = timestamp.isoformat()
    connection.execute("BEGIN IMMEDIATE")
    try:
        prior = connection.execute("""SELECT MAX(rerun_version) FROM volatility_forecast_run_summary
            WHERE requested_parametric_run_id = ? AND configuration_hash = ? AND run_status = 'SUCCESS'""",
            (parametric_run_id, config.configuration_hash)).fetchone()[0]
        expected_version = 0 if prior is None else prior + 1
        if rerun_version != expected_version:
            raise ValueError(f"Duplicate or invalid execution key; expected rerun_version {expected_version}")
        source = _one(connection, "SELECT * FROM parametric_risk_run_summary WHERE parametric_run_id = ?",
                      (parametric_run_id,))
        source_ids = tuple(source[name] if source else None for name in (
            "valuation_run_id", "exposure_run_id", "replay_run_id", "historical_risk_run_id",
        ))
        if volatility_run_id in source_ids:
            raise ValueError("Forecast run ID must differ from all upstream run IDs")
        try:
            connection.execute(
                """INSERT INTO volatility_forecast_run_summary (
                    volatility_run_id, requested_parametric_run_id, parametric_run_id,
                    valuation_run_id, exposure_run_id, replay_run_id, historical_risk_run_id,
                    configuration_version, configuration_hash, configuration_snapshot, decay_lambda,
                    forecast_method, forecast_as_of_date, forecast_horizon, forecast_horizon_unit,
                    rerun_version, rerun_reason, run_status, started_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ZERO_MEAN_NORMALIZED_EWMA', ?, 1,
                          'BUSINESS_DAY', ?, ?, 'RUNNING', ?)""",
                (volatility_run_id, parametric_run_id, parametric_run_id if source else None, *source_ids,
                 config.configuration_version, config.configuration_hash, config.configuration_snapshot,
                 config.decay, config.stage5d.stage5c.valuation_date.isoformat(), rerun_version, rerun_reason, stamp),
            )
        except sqlite3.IntegrityError as error:
            raise ValueError("Duplicate or invalid forecast run identity or execution key") from error
        _capture_inputs(connection, volatility_run_id, parametric_run_id, source, config)
        connection.execute("SAVEPOINT stage5e_calculation")
        failure: ControlFailure | None = None
        passed: set[str] = set()
        observations: dict[str, str] = {}
        minimum = tolerance = None
        try:
            require(source is not None, "source_run_eligibility", "Stage 5D run is missing")
            minimum, tolerance = _calculate(connection, volatility_run_id, source, config, passed, observations)
        except ControlFailure as error:
            failure = error
            connection.execute("ROLLBACK TO SAVEPOINT stage5e_calculation")
        connection.execute("RELEASE SAVEPOINT stage5e_calculation")
        controls = []
        for name in CONTROL_NAMES:
            ok = name in passed and (failure is None or failure.control != name)
            observed = observations.get(name, "reconciled") if ok else (
                str(failure) if failure and failure.control == name else "not evaluated because an earlier control failed"
            )
            controls.append((volatility_run_id, name, "BLOCKING", "PASS" if ok else "FAIL",
                             CONTROL_EXPECTATIONS[name], observed, None if ok else observed, stamp))
        connection.executemany("INSERT INTO volatility_forecast_control_results VALUES (?, ?, ?, ?, ?, ?, ?, ?)", controls)
        failures = sum(row[3] == "FAIL" for row in controls)
        status = "FAILED" if failure else "SUCCESS"
        coverage_status = "FAILED" if failure else str(source["coverage_status"])
        connection.execute(
            """UPDATE volatility_forecast_run_summary SET run_status = ?, coverage_status = ?,
               completed_at = ?, blocking_control_count = ?, is_reconciled = ?,
               minimum_eigenvalue = ?, eigenvalue_tolerance = ? WHERE volatility_run_id = ?""",
            (status, coverage_status, stamp, failures, int(not failure), minimum, tolerance, volatility_run_id),
        )
        reconciled = connection.execute(
            "SELECT counts_reconcile FROM volatility_forecast_run_reconciliation WHERE volatility_run_id = ?",
            (volatility_run_id,),
        ).fetchone()
        if reconciled is None or reconciled[0] != 1:
            raise ValueError("Persisted volatility forecast does not reconcile")
        connection.execute("COMMIT")
    except Exception:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    return VolatilityForecastRunSummary(volatility_run_id, status, coverage_status, failures, not failure)
