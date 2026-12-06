"""Deterministic one-business-day Monte Carlo VaR and Expected Shortfall."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import os
import platform
import sqlite3
import struct
import sys
from typing import Iterable, Sequence

import numpy as np

from commodity_analytics.monte_carlo_controls import (
    BLOCKING_CONTROLS, CONTROL_EXPECTATIONS, CONTROL_NAMES, INPUT_DATASETS,
    STAGE5E_DATASETS,
)
from commodity_analytics.monte_carlo_models import MonteCarloRiskRunSummary
from commodity_analytics.parametric_controls import (
    DATASETS, MARKET_DATASETS, ControlFailure, fingerprint, source_rows,
)
from commodity_analytics.stage5f_config import Stage5FConfig
from commodity_analytics.volatility_controls import PARAMETRIC_DATASETS, REQUIRED_UPSTREAM_DATASETS
from commodity_analytics.volatility_forecast import _source_id, _validate_config as _validate_stage5e_config


@dataclass(frozen=True)
class _Factorization:
    loadings: np.ndarray
    raw_eigenvalues: np.ndarray
    effective_eigenvalues: np.ndarray
    cluster_ids: np.ndarray
    pivot_ordinals: np.ndarray
    adjusted_covariance: np.ndarray
    tolerance: float
    maximum_adjustment: float
    reconstruction_error: float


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
        if isinstance(item, np.generic):
            return safe(item.item())
        if item is None or isinstance(item, (str, int, bool)):
            return item
        return str(item)

    return json.dumps(safe(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _runtime_metadata() -> tuple[str, str, str, str]:
    config = getattr(np.__config__, "CONFIG", {})
    metadata = {
        "python": sys.version,
        "python_implementation": platform.python_implementation(),
        "numpy": np.__version__,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "byteorder": sys.byteorder,
        "numpy_build": config,
        "thread_environment": {
            key: os.environ.get(key)
            for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")
        },
    }
    encoded = _canonical_json(metadata)
    return (
        sys.version, np.__version__,
        json.dumps(metadata, sort_keys=True, separators=(",", ":"), default=str),
        hashlib.sha256(encoded).hexdigest(),
    )


def factorize_covariance(covariance: np.ndarray, tolerance: float = 1e-12) -> _Factorization:
    """Build the canonical symmetric PSD square root within a scale-relative tolerance."""
    matrix = np.asarray(covariance, dtype=np.float64)
    if (
        matrix.shape != (97, 97) or not np.isfinite(matrix).all()
        or not math.isfinite(tolerance) or tolerance <= 0
    ):
        raise ValueError("Covariance must be a finite 97 by 97 matrix")
    scale = max(1.0, float(np.linalg.norm(matrix, ord=2)))
    tol = tolerance * scale
    if not np.allclose(matrix, matrix.T, rtol=0, atol=tol):
        raise ValueError("Covariance is not symmetric within factorisation tolerance")
    matrix = (matrix + matrix.T) * 0.5
    try:
        values, vectors = np.linalg.eigh(matrix)
    except np.linalg.LinAlgError as error:
        raise ValueError(f"Covariance eigendecomposition failed: {error}") from error
    order = np.argsort(-values, kind="stable")
    values = np.asarray(values[order], dtype=np.float64)
    vectors = np.asarray(vectors[:, order], dtype=np.float64)
    if not np.isfinite(values).all() or float(values[-1]) < -tol:
        raise ValueError("Covariance has non-finite or materially negative eigenvalues")
    if float(values[-1]) < -tol:
        raise ValueError("Covariance has a materially negative eigenvalue")

    effective = values.copy()
    effective[np.abs(effective) <= tol] = 0.0
    materially_negative = effective < 0
    if materially_negative.any():
        raise ValueError("Covariance has a materially negative eigenvalue")

    clusters: list[list[int]] = []
    zero_indices = [i for i, value in enumerate(effective) if value == 0]
    if zero_indices:
        clusters.append(zero_indices)
    positive = [i for i, value in enumerate(effective) if value > 0]
    current: list[int] = []
    for index in positive:
        if current and effective[current[0]] - effective[index] > tol:
            clusters.append(current)
            current = []
        current.append(index)
    if current:
        clusters.append(current)

    loading = np.zeros((97, 97), dtype=np.float64)
    adjusted_reference = np.zeros((97, 97), dtype=np.float64)
    cluster_ids = np.zeros(97, dtype=np.int64)
    pivots = np.zeros(97, dtype=np.int64)
    cluster_effective = np.zeros(97, dtype=np.float64)
    sign_tolerance = 64 * np.finfo(np.float64).eps
    for cluster_id, indices in enumerate(clusters, start=1):
        projector = vectors[:, indices] @ vectors[:, indices].T
        cluster_value = 0.0 if effective[indices[0]] == 0 else float(np.mean(values[indices]))
        if max(abs(float(values[i]) - cluster_value) for i in indices) > tol:
            raise ValueError("Eigenvalue clustering exceeds factorisation tolerance")
        basis: list[np.ndarray] = []
        cluster_pivots: list[int] = []
        for ordinal in range(97):
            candidate = projector[:, ordinal].copy()
            for _ in range(2):
                for prior in basis:
                    candidate -= np.dot(prior, candidate) * prior
            norm = float(np.linalg.norm(candidate))
            if norm <= sign_tolerance:
                continue
            candidate /= norm
            significant = np.flatnonzero(np.abs(candidate) > sign_tolerance)
            if not len(significant):
                continue
            if candidate[int(significant[0])] < 0:
                candidate *= -1
            basis.append(candidate)
            cluster_pivots.append(ordinal + 1)
            loading += math.sqrt(cluster_value) * np.outer(candidate, candidate)
            adjusted_reference += cluster_value * np.outer(candidate, candidate)
            if len(basis) == len(indices):
                break
        if len(basis) != len(indices):
            raise ValueError("Could not construct a canonical eigenbasis")
        for index, vector, pivot in zip(indices, basis, cluster_pivots, strict=True):
            effective[index] = cluster_value
            cluster_effective[index] = cluster_value
            cluster_ids[index] = cluster_id
            pivots[index] = pivot

    loading = (loading + loading.T) * 0.5
    adjusted = loading @ loading.T
    adjusted = (adjusted + adjusted.T) * 0.5
    reconstruction_error = max(
        float(np.linalg.norm(adjusted - adjusted_reference, ord=2)),
        float(np.linalg.norm(adjusted_reference - matrix, ord=2)),
        float(np.linalg.norm(adjusted - matrix, ord=2)),
    )
    if not np.isfinite(loading).all() or not np.isfinite(adjusted).all():
        raise ValueError("Covariance factorisation produced non-finite values")
    if reconstruction_error > tol:
        raise ValueError("Factorisation reconstruction differs from covariance beyond tolerance")
    maximum_adjustment = float(np.max(np.abs(adjusted - matrix)))
    return _Factorization(
        loading, values, cluster_effective, cluster_ids, pivots, adjusted,
        tol, maximum_adjustment, reconstruction_error,
    )


def _fingerprint_array(tag: str, metadata: object, values: np.ndarray, first_index: int = 1) -> str:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 2 or not np.isfinite(array).all():
        raise ValueError("Fingerprint array must be a finite matrix")
    array = np.where(array == 0.0, 0.0, array)
    digest = hashlib.sha256()
    digest.update(tag.encode("ascii") + b"\0")
    digest.update(_canonical_json({"metadata": metadata, "shape": array.shape, "first_index": first_index}))
    indices = np.arange(first_index, first_index + len(array), dtype=">u8")
    digest.update(indices.tobytes())
    digest.update(np.asarray(array, dtype=">f8").tobytes(order="C"))
    return digest.hexdigest()


def _table_fingerprint(
    connection: sqlite3.Connection, table: str, run_column: str, run_id: str,
) -> tuple[int, str]:
    columns = connection.execute(f"PRAGMA table_info({table})").fetchall()
    primary_key = [row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]]
    if not primary_key:
        raise ValueError(f"Dataset {table} has no primary key")
    rows = connection.execute(
        f"SELECT * FROM {table} WHERE {run_column} = ? ORDER BY {', '.join(primary_key)}", (run_id,),
    )
    return fingerprint(iter(rows))


def _coverage_fields(row: dict[str, object]) -> tuple[object, ...]:
    return tuple(row[name] for name in (
        "aggregation_level", "aggregation_key", "coverage_status", "coverage_policy_version",
        "member_contract_count", "active_risk_bearing_count", "valued_active_count",
        "unsupported_active_count", "blocked_active_count", "excluded_inactive_count",
        "out_of_scope_valued_count",
    ))


def _validate_config(config: Stage5FConfig) -> None:
    try:
        snapshot = json.loads(config.configuration_snapshot)
    except (TypeError, ValueError) as error:
        raise ValueError("Invalid Stage 5F configuration snapshot") from error
    expected_snapshot = {
        "stage": "5F",
        "configuration_version": "stage5f-1.0",
        "simulation_policy": {
            "method": "ZERO_MEAN_MULTIVARIATE_NORMAL",
            "simulation_count": 100000,
            "seed": 5052026,
            "random_number_generator": "NUMPY_PCG64",
            "normal_transform": "NUMPY_GENERATOR_STANDARD_NORMAL",
            "factorization_method": "SYMMETRIC_EIGENVALUE_SQUARE_ROOT",
            "eigenvalue_order": "DESCENDING",
            "factorization_tolerance": 1e-12,
            "simulation_tile_size": 256,
            "batch_count": 10,
            "confidence_levels": [0.95, 0.99],
            "currencies": ["EUR", "CHF"],
            "loss_sign_convention": "LOSS_POSITIVE",
            "aggregation_absolute_tolerance": 1e-9,
            "aggregation_relative_tolerance": 1e-10,
            "stability_95_relative_tolerance": 0.05,
            "stability_99_relative_tolerance": 0.10,
            "stability_standard_error_multiple": 3.0,
            "eigenspace_sign_tolerance_multiplier": 64.0,
        },
    }
    expected_hash = hashlib.sha256(config.configuration_snapshot.encode("utf-8")).hexdigest()
    expected = (
        "stage5f-1.0", 100000, 5052026, "NUMPY_PCG64",
        "NUMPY_GENERATOR_STANDARD_NORMAL", "SYMMETRIC_EIGENVALUE_SQUARE_ROOT",
        1e-12, 256, 10, (0.95, 0.99), ("EUR", "CHF"),
        1e-9, 1e-10, 0.05, 0.10, 3.0, 64.0,
    )
    actual = (
        config.configuration_version, config.simulation_count, config.seed,
        config.random_number_generator, config.normal_transform, config.factorization_method,
        config.factorization_tolerance, config.simulation_tile_size, config.batch_count,
        config.confidence_levels, config.currencies, config.aggregation_absolute_tolerance,
        config.aggregation_relative_tolerance, config.stability_95_relative_tolerance,
        config.stability_99_relative_tolerance, config.stability_standard_error_multiple,
        config.eigenspace_sign_tolerance_multiplier,
    )
    if (
        not isinstance(snapshot, dict) or snapshot != expected_snapshot
        or config.configuration_hash != expected_hash
        or config.configuration_snapshot != json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
        or actual != expected or config.stage5e.configuration_version != "stage5e-1.0"
        or config.stage5e.stage5d.stage5c.expected_aggregation_groups != 18
    ):
        raise ValueError("Invalid Stage 5F configuration")
    _validate_stage5e_config(config.stage5e)


def _capture_inputs(
    connection: sqlite3.Connection,
    monte_carlo_run_id: str,
    volatility_run_id: str,
    source: dict[str, object] | None,
    config: Stage5FConfig,
) -> tuple[dict[str, tuple[int, str] | None], dict[str, object]]:
    lineage_names = (
            "valuation_run_id", "exposure_run_id", "replay_run_id", "historical_risk_run_id",
    )
    source_ids = (
        tuple(str(source[name]) for name in lineage_names)
        if source is not None and all(source[name] is not None for name in lineage_names)
        else None
    )
    parametric_id = str(source["parametric_run_id"]) if source and source["parametric_run_id"] else None
    stage5e_inputs = {}
    if source is not None:
        stage5e_inputs = {
            str(row["dataset_name"]): row for row in _rows(
                connection,
                "SELECT * FROM volatility_forecast_inputs WHERE volatility_run_id = ?",
                (volatility_run_id,),
            )
        }
    start = config.stage5e.stage5d.stage5c.historical_start_date.isoformat()
    end = config.stage5e.stage5d.stage5c.historical_end_date.isoformat()
    portfolio = config.stage5e.stage5d.stage5c.portfolio_id
    required = set(REQUIRED_UPSTREAM_DATASETS) | set(PARAMETRIC_DATASETS) | set(STAGE5E_DATASETS)
    captured: dict[str, tuple[int, str] | None] = {}
    records: list[tuple[object, ...]] = []

    def add(
        name: str, source_run_id: str | None, scope: str,
        result: tuple[int, str] | None, reason: str | None = None,
        force_missing: bool = False,
    ) -> None:
        if result is None and force_missing:
            status, count, digest = "MISSING", None, None
            status_reason = reason or "Required source dataset is unavailable"
        elif result is None:
            status, count, digest = "NOT_EVALUATED", None, None
            status_reason = reason or "Required parent lineage is unavailable"
        elif force_missing or (result[0] == 0 and name in required):
            status, count, digest = "MISSING", None, None
            status_reason = reason or "Required source dataset has no rows"
        else:
            status, count, digest = "PRESENT", result[0], result[1]
            status_reason = None
        captured[name] = result if status == "PRESENT" else None
        records.append((
            monte_carlo_run_id, name, source_run_id, scope, "stage5f-input-v1",
            count, digest, status, status_reason,
        ))

    for dataset in DATASETS:
        if source_ids is None:
            add(dataset, None, "source run unavailable", None)
            continue
        source_id = _source_id(dataset, source_ids)
        if dataset == "contracts":
            scope = f"portfolio_id={portfolio}"
        elif dataset in MARKET_DATASETS:
            scope = f"window={start}..{end}" if dataset != "markets" else "all markets"
        else:
            scope = f"run_id={source_id}"
        try:
            result = fingerprint(source_rows(
                connection, dataset, source_id, start, end, portfolio,
            ))
        except (sqlite3.OperationalError, ValueError) as error:
            add(dataset, source_id, scope, None, f"Source query unavailable: {error}", force_missing=True)
            continue
        if result is not None:
            add(dataset, source_id, scope, result)

    for dataset in PARAMETRIC_DATASETS:
        if parametric_id is None:
            add(dataset, None, "Stage 5D run unavailable", None)
            continue
        try:
            result = _table_fingerprint(connection, dataset, "parametric_run_id", parametric_id)
        except (sqlite3.OperationalError, ValueError) as error:
            add(dataset, parametric_id, f"parametric_run_id={parametric_id}", None,
                f"Stage 5D dataset unavailable: {error}", force_missing=True)
            continue
        if result is not None:
            add(dataset, parametric_id, f"parametric_run_id={parametric_id}", result)

    for dataset in STAGE5E_DATASETS:
        try:
            result = _table_fingerprint(connection, dataset, "volatility_run_id", volatility_run_id)
        except (sqlite3.OperationalError, ValueError) as error:
            add(dataset, volatility_run_id, f"volatility_run_id={volatility_run_id}",
                None, f"Stage 5E dataset unavailable: {error}", force_missing=True)
            continue
        if result is not None:
            add(dataset, volatility_run_id, f"volatility_run_id={volatility_run_id}", result)

    if len(records) != 44:
        raise ValueError(f"Expected 44 input provenance records, found {len(records)}")
    connection.executemany(
        "INSERT INTO monte_carlo_risk_inputs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", records,
    )

    if source is not None:
        for dataset in (*DATASETS, *PARAMETRIC_DATASETS):
            current = records[INPUT_DATASETS.index(dataset)]
            original = stage5e_inputs.get(dataset)
            if original is None:
                raise ControlFailure("input_provenance_integrity", f"Stage 5E provenance is missing {dataset}")
            if (
                current[7] != "PRESENT"
                or original["presence_status"] != "PRESENT"
                or current[5] != original["record_count"]
                or current[6] != original["content_fingerprint"]
            ):
                raise ControlFailure(
                    "input_provenance_integrity",
                    f"Stage 5E input fingerprint differs for {dataset}",
                )
    return captured, {str(row["dataset_name"]): row for row in records_to_dict(records)}


def records_to_dict(records: Iterable[tuple[object, ...]]) -> list[dict[str, object]]:
    names = (
        "monte_carlo_run_id", "dataset_name", "source_run_id", "selection_scope",
        "source_version", "record_count", "content_fingerprint", "presence_status", "status_reason",
    )
    return [dict(zip(names, record, strict=True)) for record in records]


def _validate_sources(
    connection: sqlite3.Connection,
    source: dict[str, object],
    config: Stage5FConfig,
    passed: set[str],
    observations: dict[str, str],
) -> tuple[dict[str, object], dict[str, object]]:
    expected_ids = (
        source["valuation_run_id"], source["exposure_run_id"],
        source["replay_run_id"], source["historical_risk_run_id"],
    )
    if (
        source["run_status"] != "SUCCESS" or source["is_reconciled"] != 1
        or source["coverage_status"] not in ("FULL", "PARTIAL")
        or source["configuration_hash"] != config.stage5e.configuration_hash
        or any(value is None for value in expected_ids)
        or len(set(expected_ids)) != 1
    ):
        raise ControlFailure(
            "source_run_eligibility",
            "Stage 5E must be successful, reconciled, configuration-matched and have consistent lineage",
        )
    volatility_id = str(source["volatility_run_id"])
    parametric_id = str(source["parametric_run_id"])
    stage5e_reconciliation = _one(
        connection, "SELECT * FROM volatility_forecast_run_reconciliation WHERE volatility_run_id = ?",
        (volatility_id,),
    )
    parametric = _one(
        connection, "SELECT * FROM parametric_risk_run_summary WHERE parametric_run_id = ?",
        (parametric_id,),
    )
    parametric_reconciliation = _one(
        connection, "SELECT * FROM parametric_risk_run_reconciliation WHERE parametric_run_id = ?",
        (parametric_id,),
    )
    if (
        stage5e_reconciliation is None or stage5e_reconciliation["counts_reconcile"] != 1
        or parametric is None or parametric["run_status"] != "SUCCESS"
        or parametric["is_reconciled"] != 1
        or parametric["configuration_hash"] != config.stage5e.stage5d.configuration_hash
        or parametric_reconciliation is None or parametric_reconciliation["is_reconciled"] != 1
        or any(parametric[name] != source[name] for name in (
            "valuation_run_id", "exposure_run_id", "replay_run_id", "historical_risk_run_id",
        ))
        or source["forecast_as_of_date"] != config.stage5e.stage5d.stage5c.valuation_date.isoformat()
        or source["forecast_horizon"] != 1
        or source["forecast_horizon_unit"] != "BUSINESS_DAY"
    ):
        raise ControlFailure(
            "source_run_eligibility",
            "Stage 5D/5E summaries, reconciliation, configuration or lineage do not match",
        )
    passed.add("source_run_eligibility")
    observations["source_run_eligibility"] = (
        f"volatility={volatility_id}, parametric={parametric_id}, upstream={expected_ids}"
    )
    return parametric, stage5e_reconciliation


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
    stage5e_coverage = _rows(
        connection,
        """SELECT * FROM volatility_forecast_group_coverage
           WHERE volatility_run_id = ? ORDER BY aggregation_level, aggregation_key""",
        (str(source["volatility_run_id"]),),
    )
    historical_coverage = _rows(
        connection,
        """SELECT * FROM historical_risk_group_coverage
           WHERE run_id = ? ORDER BY aggregation_level, aggregation_key""",
        (historical_id,),
    )
    fields = (
        "aggregation_level", "aggregation_key", "coverage_status", "coverage_policy_version",
        "member_contract_count", "active_risk_bearing_count", "valued_active_count",
        "unsupported_active_count", "blocked_active_count", "excluded_inactive_count",
        "out_of_scope_valued_count",
    )
    if not (len(stage5d_coverage) == len(stage5e_coverage) == len(historical_coverage) == 18):
        raise ControlFailure("source_coverage_reconciliation", "Expected 18 coverage groups at all upstream stages")
    if any(row["coverage_status"] == "BLOCKED" for row in stage5d_coverage):
        raise ControlFailure("source_coverage_reconciliation", "A source coverage group is blocked")
    if any(
        tuple(row[name] for name in fields) != tuple(expected[name] for name in fields)
        for rows, expected_rows in (
            (stage5e_coverage, stage5d_coverage),
            (stage5d_coverage, historical_coverage),
        )
        for row, expected in zip(rows, expected_rows, strict=True)
    ):
        raise ControlFailure("source_coverage_reconciliation", "Stage 5D/5E coverage differs from Stage 5C.1")
    passed.add("source_coverage_reconciliation")
    observations["source_coverage_reconciliation"] = "18 Stage 5D/5E groups match Stage 5C.1"
    passed.add("group_coverage_reconciliation")
    observations["group_coverage_reconciliation"] = "18 Stage 5D groups match Stage 5C.1 and Stage 5E"
    return tuple(stage5d_coverage)


def _load_factor_covariance(
    connection: sqlite3.Connection,
    source: dict[str, object],
    coverage: Sequence[dict[str, object]],
    passed: set[str],
    observations: dict[str, str],
) -> tuple[list[dict[str, object]], np.ndarray]:
    volatility_id = str(source["volatility_run_id"])
    parametric_id = str(source["parametric_run_id"])
    volatility_factors = _rows(
        connection,
        """SELECT * FROM volatility_forecast_factors
           WHERE volatility_run_id = ? ORDER BY factor_ordinal""",
        (volatility_id,),
    )
    parametric_factors = _rows(
        connection,
        """SELECT * FROM parametric_risk_factors
           WHERE parametric_run_id = ? ORDER BY factor_ordinal""",
        (parametric_id,),
    )
    if len(volatility_factors) != 97 or len(parametric_factors) != 97:
        raise ControlFailure("factor_identity_reconciliation", "Expected 97 factors in Stage 5D and Stage 5E")
    factor_fields = ("factor_id", "factor_ordinal", "factor_type", "market_id", "curve_rank")
    if any(
        tuple(left[name] for name in factor_fields) != tuple(right[name] for name in factor_fields)
        or int(left["factor_ordinal"]) != index + 1
        for index, (left, right) in enumerate(zip(volatility_factors, parametric_factors, strict=True))
    ):
        raise ControlFailure("factor_identity_reconciliation", "Stage 5D and Stage 5E factor identity/order differs")
    covariance_rows = _rows(
        connection,
        """SELECT * FROM volatility_forecast_covariance
           WHERE volatility_run_id = ? ORDER BY factor_ordinal_1, factor_ordinal_2""",
        (volatility_id,),
    )
    if len(covariance_rows) != 4753:
        raise ControlFailure("covariance_input_reconciliation", "Expected 4753 Stage 5E covariance entries")
    covariance = np.zeros((97, 97), dtype=np.float64)
    expected_pairs = ((i, j) for i in range(97) for j in range(i, 97))
    for row, (i, j) in zip(covariance_rows, expected_pairs, strict=True):
        value = row["forecast_covariance"]
        if (
            int(row["factor_ordinal_1"]) != i + 1 or int(row["factor_ordinal_2"]) != j + 1
            or value is None or not math.isfinite(float(value))
        ):
            raise ControlFailure("covariance_input_reconciliation", f"Invalid covariance entry {i + 1},{j + 1}")
        covariance[i, j] = covariance[j, i] = float(value)
    if not np.isfinite(covariance).all():
        raise ControlFailure("covariance_input_reconciliation", "Covariance contains non-finite values")
    passed.update(("factor_identity_reconciliation", "covariance_input_reconciliation"))
    observations["factor_identity_reconciliation"] = "97 factors match exact Stage 5D ordering"
    observations["covariance_input_reconciliation"] = "4753 finite Stage 5E covariance entries"
    return volatility_factors, covariance


def _load_sensitivities(
    connection: sqlite3.Connection,
    source: dict[str, object],
    factors: Sequence[dict[str, object]],
    coverage: Sequence[dict[str, object]],
    config: Stage5FConfig,
    passed: set[str],
    observations: dict[str, str],
) -> dict[tuple[str, str, str], np.ndarray | None]:
    rows = _rows(
        connection,
        """SELECT * FROM parametric_group_sensitivities
           WHERE parametric_run_id = ? ORDER BY aggregation_level, aggregation_key, factor_id""",
        (str(source["parametric_run_id"]),),
    )
    if len(rows) != 18 * 97:
        raise ControlFailure("group_sensitivity_reconciliation", "Expected 1746 Stage 5D sensitivities")
    ordered_factors = [str(row["factor_id"]) for row in factors]
    grouped: dict[tuple[str, str], dict[str, dict[str, object]]] = {}
    for row in rows:
        key = (str(row["aggregation_level"]), str(row["aggregation_key"]))
        factor_id = str(row["factor_id"])
        if factor_id in grouped.setdefault(key, {}):
            raise ControlFailure("group_sensitivity_reconciliation", f"Duplicate factor sensitivity for {key}")
        grouped[key][factor_id] = row
    sensitivities: dict[tuple[str, str, str], np.ndarray | None] = {}
    for group in coverage:
        key = (str(group["aggregation_level"]), str(group["aggregation_key"]))
        group_rows = grouped.get(key, {})
        if len(group_rows) != 97:
            raise ControlFailure("group_sensitivity_reconciliation", f"Missing sensitivity rows for {key}")
        status = str(group["coverage_status"])
        if any(str(row["coverage_status"]) != status for row in group_rows.values()):
            raise ControlFailure("group_sensitivity_reconciliation", f"Sensitivity coverage differs for {key}")
        for currency, column in (("EUR", "coefficient_eur"), ("CHF", "coefficient_chf")):
            vector = np.empty(97, dtype=np.float64)
            for index, factor_id in enumerate(ordered_factors):
                row = group_rows.get(factor_id)
                if row is None:
                    raise ControlFailure("group_sensitivity_reconciliation", f"Missing {factor_id} sensitivity for {key}")
                value = row[column]
                if status == "UNSUPPORTED_ACTIVE":
                    if value is not None:
                        raise ControlFailure(
                            "group_sensitivity_reconciliation",
                            f"Unsupported group has numeric {currency} sensitivity: {key}",
                        )
                    vector = None
                    break
                if value is None or not math.isfinite(float(value)):
                    raise ControlFailure(
                        "group_sensitivity_reconciliation",
                        f"Missing/non-finite {currency} sensitivity for {key}",
                    )
                vector[index] = float(value)
            if vector is not None and status in ("EXCLUDED_INACTIVE", "NO_ACTIVE_EXPOSURE") and np.any(vector != 0):
                raise ControlFailure(
                    "group_sensitivity_reconciliation", f"Inactive group has non-zero sensitivity: {key}",
                )
            sensitivities[(key[0], key[1], currency)] = vector

    levels = config.stage5e.stage5d.stage5c.aggregation_levels
    coverage_index = {
        (str(row["aggregation_level"]), str(row["aggregation_key"])): row for row in coverage
    }
    portfolio_key = ("PORTFOLIO", config.stage5e.stage5d.stage5c.portfolio_id)
    if portfolio_key not in coverage_index:
        raise ControlFailure("group_sensitivity_reconciliation", "Portfolio sensitivity row is missing")
    for level in levels:
        if level == "PORTFOLIO":
            continue
        children = [row for row in coverage if row["aggregation_level"] == level]
        for currency in config.currencies:
            portfolio_vector = sensitivities[(*portfolio_key, currency)]
            if portfolio_vector is None:
                continue
            known = [
                sensitivities[(str(row["aggregation_level"]), str(row["aggregation_key"]), currency)]
                for row in children
            ]
            known = [vector for vector in known if vector is not None]
            if not np.allclose(
                np.sum(known, axis=0) if known else np.zeros(97),
                portfolio_vector,
                rtol=config.aggregation_relative_tolerance,
                atol=config.aggregation_absolute_tolerance,
            ):
                raise ControlFailure(
                    "group_sensitivity_reconciliation",
                    f"{currency} sensitivities do not reconcile across {level}",
                )
    passed.add("group_sensitivity_reconciliation")
    observations["group_sensitivity_reconciliation"] = "1746 ordered EUR/CHF sensitivities reconcile"
    return sensitivities


def _update_stream_hash(
    digest: "hashlib._Hash",
    values: np.ndarray,
    first_scenario: int,
) -> None:
    matrix = np.asarray(values, dtype=np.float64)
    if not np.isfinite(matrix).all():
        raise ValueError("Simulation stream contains a non-finite value")
    matrix = np.where(matrix == 0.0, 0.0, matrix)
    for offset, row in enumerate(matrix):
        digest.update(struct.pack(">Q", first_scenario + offset))
        digest.update(np.asarray(row, dtype=">f8").tobytes(order="C"))


def _new_stream_hash(tag: str, metadata: object, width: int) -> "hashlib._Hash":
    digest = hashlib.sha256()
    digest.update(tag.encode("ascii") + b"\0")
    digest.update(_canonical_json({"metadata": metadata, "width": width}))
    return digest


def _simulate(
    factorization: _Factorization,
    factors: Sequence[dict[str, object]],
    coverage: Sequence[dict[str, object]],
    sensitivities: dict[tuple[str, str, str], np.ndarray | None],
    config: Stage5FConfig,
    monte_carlo_run_id: str,
) -> tuple[dict[tuple[str, str, str], np.ndarray | None], str, dict[tuple[str, str, str], str]]:
    factor_ids = [str(row["factor_id"]) for row in factors]
    pnl_chunks: dict[tuple[str, str, str], list[np.ndarray] | None] = {}
    pnl_hashers: dict[tuple[str, str, str], object] = {}
    for group in coverage:
        level, key, status = (str(group[name]) for name in (
            "aggregation_level", "aggregation_key", "coverage_status",
        ))
        for currency in config.currencies:
            identity = (level, key, currency)
            vector = sensitivities[identity]
            if status == "UNSUPPORTED_ACTIVE":
                pnl_chunks[identity] = None
                continue
            if vector is None:
                raise ControlFailure("scenario_pnl_integrity", f"Missing supported sensitivity {identity}")
            pnl_chunks[identity] = []
            pnl_hashers[identity] = _new_stream_hash(
                "STAGE5F-GROUP-PNL-V1",
                {"group": [level, key], "currency": currency, "scenario_count": config.simulation_count},
                1,
            )

    factor_hasher = _new_stream_hash(
        "STAGE5F-FACTOR-RETURNS-V1",
        {"factors": factor_ids, "scenario_count": config.simulation_count},
        len(factor_ids),
    )
    rng = np.random.Generator(np.random.PCG64(config.seed))
    for start in range(0, config.simulation_count, config.simulation_tile_size):
        size = min(config.simulation_tile_size, config.simulation_count - start)
        normals = rng.standard_normal((size, 97))
        returns = normals @ factorization.loadings.T
        if not np.isfinite(returns).all():
            raise ControlFailure("simulation_integrity", "Generated factor returns are non-finite")
        _update_stream_hash(factor_hasher, returns, start + 1)
        for group in coverage:
            level, key, status = (str(group[name]) for name in (
                "aggregation_level", "aggregation_key", "coverage_status",
            ))
            if status == "UNSUPPORTED_ACTIVE":
                continue
            for currency in config.currencies:
                identity = (level, key, currency)
                pnl = returns @ sensitivities[identity]
                if not np.isfinite(pnl).all():
                    raise ControlFailure("scenario_pnl_integrity", f"Non-finite scenario P&L for {identity}")
                pnl_chunks[identity].append(np.asarray(pnl, dtype=np.float64))
                _update_stream_hash(pnl_hashers[identity], pnl.reshape(-1, 1), start + 1)
    pnl_streams: dict[tuple[str, str, str], np.ndarray | None] = {}
    pnl_fingerprints: dict[tuple[str, str, str], str] = {}
    for identity, chunks in pnl_chunks.items():
        if chunks is None:
            pnl_streams[identity] = None
        else:
            values = np.concatenate(chunks)
            if len(values) != config.simulation_count or not np.isfinite(values).all():
                raise ControlFailure("scenario_pnl_integrity", f"Incomplete P&L stream for {identity}")
            pnl_streams[identity] = values
            pnl_fingerprints[identity] = pnl_hashers[identity].hexdigest()
    return pnl_streams, factor_hasher.hexdigest(), pnl_fingerprints


def _empirical_metrics(
    pnl: np.ndarray, confidence: float,
) -> tuple[int, int, float, float, float, float]:
    values = np.asarray(pnl, dtype=np.float64)
    if values.ndim != 1 or not np.isfinite(values).all():
        raise ValueError("P&L observations must be a finite vector")
    losses = np.sort(-values, kind="stable")
    rank = int(math.ceil(confidence * len(losses)))
    tail_count = len(losses) - rank
    if tail_count <= 0:
        raise ValueError("Expected Shortfall tail is empty")
    var = float(losses[rank - 1])
    es = float(np.mean(losses[rank:]))
    if not math.isfinite(var) or not math.isfinite(es) or var < 0 or es < var:
        raise ValueError("Monte Carlo loss-positive VaR/ES is invalid")
    return rank, tail_count, var, es, -var, -es


def _batch_stability(
    pnl: np.ndarray, confidence: float, config: Stage5FConfig,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    batch_size = config.simulation_count // config.batch_count
    if batch_size * config.batch_count != config.simulation_count:
        raise ValueError("Simulation count must divide evenly into batches")
    full_rank, full_tail, full_var, full_es, boundary, tail_mean = _empirical_metrics(pnl, confidence)
    full_mean = float(np.mean(pnl))
    full_std = float(np.std(pnl, ddof=1))
    batch_records: list[dict[str, object]] = []
    batch_vars: list[float] = []
    batch_ess: list[float] = []
    for batch in range(config.batch_count):
        first = batch * batch_size
        values = pnl[first:first + batch_size]
        rank, tail_count, var, es, _, _ = _empirical_metrics(values, confidence)
        batch_records.append({
            "batch_index": batch + 1,
            "scenario_count": batch_size,
            "pnl_mean": float(np.mean(values)),
            "pnl_standard_deviation": float(np.std(values, ddof=1)),
            "var_rank_index": rank,
            "es_tail_count": tail_count,
            "value_at_risk_loss": var,
            "expected_shortfall_loss": es,
            "first_scenario": first + 1,
        })
        batch_vars.append(var)
        batch_ess.append(es)
    var_batch_mean = float(np.mean(batch_vars))
    es_batch_mean = float(np.mean(batch_ess))
    var_se = float(np.std(batch_vars, ddof=1) / math.sqrt(config.batch_count))
    es_se = float(np.std(batch_ess, ddof=1) / math.sqrt(config.batch_count))
    relative_tolerance = (
        config.stability_95_relative_tolerance
        if confidence == 0.95 else config.stability_99_relative_tolerance
    )
    materiality = config.aggregation_absolute_tolerance + relative_tolerance * full_std
    var_difference = abs(full_var - var_batch_mean)
    es_difference = abs(full_es - es_batch_mean)
    threshold_var = max(config.stability_standard_error_multiple * var_se, materiality)
    threshold_es = max(config.stability_standard_error_multiple * es_se, materiality)
    unstable = var_difference > threshold_var or es_difference > threshold_es
    return ({
        "scenario_count": len(pnl),
        "pnl_mean": full_mean,
        "pnl_standard_deviation": full_std,
        "var_rank_index": full_rank,
        "es_tail_count": full_tail,
        "value_at_risk_loss": full_var,
        "expected_shortfall_loss": full_es,
        "var_boundary_pnl": boundary,
        "es_tail_mean_pnl": tail_mean,
        "batch_var_mean": var_batch_mean,
        "batch_var_standard_error": var_se,
        "batch_es_mean": es_batch_mean,
        "batch_es_standard_error": es_se,
        "var_stability_difference": var_difference,
        "es_stability_difference": es_difference,
        "stability_status": "WARN" if unstable else "PASS",
        "var_stability_threshold": threshold_var,
        "es_stability_threshold": threshold_es,
    }, batch_records)


def _inactive_metrics(
    confidence: float, config: Stage5FConfig,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    rank, tail_count = (
        (95000, 5000) if confidence == 0.95 else (99000, 1000)
    )
    batch_rank, batch_tail = (
        (9500, 500) if confidence == 0.95 else (9900, 100)
    )
    summary = {
        "scenario_count": config.simulation_count,
        "pnl_mean": 0.0,
        "pnl_standard_deviation": 0.0,
        "var_rank_index": rank,
        "es_tail_count": tail_count,
        "value_at_risk_loss": 0.0,
        "expected_shortfall_loss": 0.0,
        "var_boundary_pnl": 0.0,
        "es_tail_mean_pnl": 0.0,
        "batch_var_mean": 0.0,
        "batch_var_standard_error": 0.0,
        "batch_es_mean": 0.0,
        "batch_es_standard_error": 0.0,
        "var_stability_difference": 0.0,
        "es_stability_difference": 0.0,
        "stability_status": "PASS",
        "var_stability_threshold": config.aggregation_absolute_tolerance,
        "es_stability_threshold": config.aggregation_absolute_tolerance,
    }
    batches = [{
        "batch_index": index + 1,
        "scenario_count": 10000,
        "pnl_mean": 0.0,
        "pnl_standard_deviation": 0.0,
        "var_rank_index": batch_rank,
        "es_tail_count": batch_tail,
        "value_at_risk_loss": 0.0,
        "expected_shortfall_loss": 0.0,
        "first_scenario": index * 10000 + 1,
    } for index in range(config.batch_count)]
    return summary, batches


def _fingerprint_float_rows(tag: str, metadata: object, rows: Iterable[Sequence[object]]) -> str:
    digest = hashlib.sha256()
    digest.update(tag.encode("ascii") + b"\0")
    digest.update(_canonical_json(metadata))
    for row in rows:
        digest.update(_canonical_json(list(row)))
    return digest.hexdigest()


def _pnl_stream_fingerprint(
    identity: tuple[str, str, str], values: np.ndarray, first_scenario: int = 1,
) -> str:
    level, key, currency = identity
    array = np.asarray(values, dtype=np.float64).reshape(-1)
    if not np.isfinite(array).all():
        raise ValueError(f"Non-finite P&L stream for {identity}")
    digest = _new_stream_hash(
        "STAGE5F-GROUP-PNL-V1",
        {"group": [level, key], "currency": currency, "scenario_count": len(array),
         "first_scenario": first_scenario},
        1,
    )
    _update_stream_hash(digest, array.reshape(-1, 1), first_scenario)
    return digest.hexdigest()


def _calculate(
    connection: sqlite3.Connection,
    monte_carlo_run_id: str,
    source: dict[str, object],
    input_rows: dict[str, dict[str, object]],
    config: Stage5FConfig,
    passed: set[str],
    observations: dict[str, str],
) -> dict[str, object]:
    parametric, _ = _validate_sources(connection, source, config, passed, observations)
    if (
        config.seed != 5052026 or config.random_number_generator != "NUMPY_PCG64"
        or config.normal_transform != "NUMPY_GENERATOR_STANDARD_NORMAL"
        or config.simulation_count != 100000 or config.simulation_tile_size != 256
    ):
        raise ControlFailure("rng_policy_integrity", "Simulation seed, RNG or draw policy differs")
    passed.add("rng_policy_integrity")
    observations["rng_policy_integrity"] = (
        f"PCG64 seed={config.seed}, NumPy={np.__version__}, tile={config.simulation_tile_size}"
    )
    if any(row["presence_status"] != "PRESENT" for row in input_rows.values()):
        raise ControlFailure("input_provenance_integrity", "One or more of the 44 required input snapshots is missing")
    passed.add("input_provenance_integrity")
    observations["input_provenance_integrity"] = "44 current snapshots match Stage 5E provenance"

    coverage = _validate_coverage(connection, source, passed, observations)
    factors, covariance = _load_factor_covariance(
        connection, source, coverage, passed, observations,
    )

    stored_factor_volatility = _rows(
        connection,
        """SELECT factor_ordinal, forecast_variance, forecast_volatility
           FROM volatility_forecast_factors WHERE volatility_run_id = ? ORDER BY factor_ordinal""",
        (str(source["volatility_run_id"]),),
    )
    if any(
        not math.isclose(
            float(row["forecast_variance"]), float(covariance[index, index]),
            rel_tol=1e-10, abs_tol=1e-14,
        )
        or not math.isclose(
            float(row["forecast_volatility"]) ** 2, float(covariance[index, index]),
            rel_tol=1e-10, abs_tol=1e-14,
        )
        for index, row in enumerate(stored_factor_volatility)
    ):
        raise ControlFailure("covariance_input_reconciliation", "Stage 5E factor variances differ from covariance diagonal")

    sensitivities = _load_sensitivities(
        connection, source, factors, coverage, config, passed, observations,
    )
    try:
        factorization = factorize_covariance(
            covariance, config.stage5f_tolerance if hasattr(config, "stage5f_tolerance")
            else config.factorization_tolerance,
        )
    except ValueError as error:
        raise ControlFailure("covariance_factorization_integrity", str(error)) from error
    passed.add("covariance_factorization_integrity")
    observations["covariance_factorization_integrity"] = (
        f"minimum eigenvalue={factorization.raw_eigenvalues[-1]}, "
        f"tolerance={factorization.tolerance}, "
        f"maximum reconstruction error={factorization.reconstruction_error}"
    )

    factor_ids = [str(row["factor_id"]) for row in factors]
    adjusted_covariance_fingerprint = _fingerprint_array(
        "STAGE5F-ADJUSTED-COVARIANCE-V1", factor_ids, factorization.adjusted_covariance,
    )
    connection.executemany(
        "INSERT INTO monte_carlo_factor_loadings VALUES (?, ?, ?, ?)",
        (
            (monte_carlo_run_id, i + 1, j + 1, float(factorization.loadings[i, j]))
            for i in range(97) for j in range(97)
        ),
    )
    connection.executemany(
        "INSERT INTO monte_carlo_factorization_eigenvalues VALUES (?, ?, ?, ?, ?, ?)",
        (
            (
                monte_carlo_run_id, i + 1, float(factorization.raw_eigenvalues[i]),
                float(factorization.effective_eigenvalues[i]), int(factorization.cluster_ids[i]),
                int(factorization.pivot_ordinals[i]),
            )
            for i in range(97)
        ),
    )
    for row in coverage:
        connection.execute(
            "INSERT INTO monte_carlo_risk_group_coverage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (monte_carlo_run_id, str(source["parametric_run_id"]), *_coverage_fields(row)),
        )

    pnl_streams, factor_return_fingerprint, pnl_fingerprints = _simulate(
        factorization, factors, coverage, sensitivities, config, monte_carlo_run_id,
    )
    passed.add("simulation_integrity")
    passed.add("scenario_pnl_integrity")
    observations["simulation_integrity"] = (
        f"{config.simulation_count} draws, seed={config.seed}, tile={config.simulation_tile_size}"
    )
    observations["scenario_pnl_integrity"] = "All measured group/currency P&L streams are finite"

    group_index = {
        (str(row["aggregation_level"]), str(row["aggregation_key"])): row for row in coverage
    }
    portfolio_key = ("PORTFOLIO", config.stage5e.stage5d.stage5c.portfolio_id)
    portfolio = group_index[portfolio_key]
    aggregation_rows: list[tuple[object, ...]] = []
    levels = config.stage5e.stage5d.stage5c.aggregation_levels
    for level in levels:
        if level == "PORTFOLIO":
            continue
        children = [row for row in coverage if row["aggregation_level"] == level]
        for currency in config.currencies:
            portfolio_stream = pnl_streams[(*portfolio_key, currency)]
            if portfolio_stream is None:
                if any(
                    row["coverage_status"] in ("FULLY_MEASURED", "PARTIALLY_MEASURED")
                    for row in children
                ):
                    raise ControlFailure(
                        "portfolio_aggregation_reconciliation",
                        f"{level}/{currency} has measured children but unsupported portfolio coverage",
                    )
                aggregation_rows.append((
                    monte_carlo_run_id, level, currency, "NOT_APPLICABLE", 0, 0,
                    None, None, None,
                ))
                continue
            child_streams = [
                pnl_streams[(str(row["aggregation_level"]), str(row["aggregation_key"]), currency)]
                for row in children
            ]
            measured = [stream for stream in child_streams if stream is not None]
            child_sum = np.sum(measured, axis=0) if measured else np.zeros(config.simulation_count)
            residual = np.abs(child_sum - portfolio_stream)
            tolerance = config.aggregation_absolute_tolerance + config.aggregation_relative_tolerance * np.maximum(
                np.abs(child_sum), np.abs(portfolio_stream),
            )
            worst = int(np.argmax(residual))
            if np.any(residual > tolerance):
                raise ControlFailure(
                    "portfolio_aggregation_reconciliation",
                    f"{level}/{currency}, scenario {worst + 1}, residual={residual[worst]}, "
                    f"tolerance={tolerance[worst]}",
                )
            aggregation_rows.append((
                monte_carlo_run_id, level, currency, "PASS", config.simulation_count,
                config.simulation_count, worst + 1, float(residual[worst]), float(tolerance[worst]),
            ))
    connection.executemany(
        "INSERT INTO monte_carlo_aggregation_reconciliation VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        aggregation_rows,
    )
    passed.add("portfolio_aggregation_reconciliation")
    observations["portfolio_aggregation_reconciliation"] = (
        f"{len(aggregation_rows)} dimension/currency reconciliations; "
        f"{sum(row[3] == 'NOT_APPLICABLE' for row in aggregation_rows)} unsupported portfolio cases"
    )

    result_rows: list[tuple[object, ...]] = []
    batch_rows: list[tuple[object, ...]] = []
    result_fingerprint_rows: list[tuple[object, ...]] = []
    unstable: list[tuple[str, str, str, float, float]] = []
    for group in coverage:
        level, key, status = (str(group[name]) for name in (
            "aggregation_level", "aggregation_key", "coverage_status",
        ))
        for currency in config.currencies:
            identity = (level, key, currency)
            stream = pnl_streams[identity]
            digest = pnl_fingerprints.get(identity)
            for confidence in config.confidence_levels:
                if status == "UNSUPPORTED_ACTIVE":
                    metrics: dict[str, object] = {
                        name: None for name in (
                            "scenario_count", "pnl_mean", "pnl_standard_deviation", "var_rank_index",
                            "es_tail_count", "value_at_risk_loss", "expected_shortfall_loss",
                            "var_boundary_pnl", "es_tail_mean_pnl", "batch_var_mean",
                            "batch_var_standard_error", "batch_es_mean", "batch_es_standard_error",
                            "var_stability_difference", "es_stability_difference",
                            "var_stability_threshold", "es_stability_threshold", "stability_status",
                        )
                    }
                    digest = None
                    batch_metrics = [{
                        "batch_index": index + 1, "scenario_count": None, "pnl_mean": None,
                        "pnl_standard_deviation": None, "var_rank_index": None, "es_tail_count": None,
                        "value_at_risk_loss": None, "expected_shortfall_loss": None,
                        "first_scenario": index * 10000 + 1,
                    } for index in range(config.batch_count)]
                elif status in ("EXCLUDED_INACTIVE", "NO_ACTIVE_EXPOSURE"):
                    metrics, batch_metrics = _inactive_metrics(confidence, config)
                    if stream is None or np.any(stream != 0):
                        raise ControlFailure(
                            "scenario_pnl_integrity", f"Inactive group has non-zero or absent P&L stream: {identity}",
                        )
                else:
                    if stream is None:
                        raise ControlFailure("scenario_pnl_integrity", f"Measured group has no P&L stream: {identity}")
                    try:
                        metrics, batch_metrics = _batch_stability(stream, confidence, config)
                    except ValueError as error:
                        raise ControlFailure("var_es_reconciliation", str(error)) from error
                    if metrics["stability_status"] == "WARN":
                        unstable.append((
                            level, key, currency,
                            float(metrics["var_stability_difference"]),
                            float(metrics["es_stability_difference"]),
                        ))
                result_rows.append((
                    monte_carlo_run_id, level, key, status, currency, confidence,
                    metrics["scenario_count"], metrics["pnl_mean"], metrics["pnl_standard_deviation"],
                    metrics["var_rank_index"], metrics["es_tail_count"],
                    metrics["value_at_risk_loss"], metrics["expected_shortfall_loss"],
                    metrics["var_boundary_pnl"], metrics["es_tail_mean_pnl"],
                    metrics["batch_var_mean"], metrics["batch_var_standard_error"],
                    metrics["batch_es_mean"], metrics["batch_es_standard_error"],
                    metrics["var_stability_difference"], metrics["es_stability_difference"],
                    metrics["var_stability_threshold"], metrics["es_stability_threshold"],
                    metrics["stability_status"], digest,
                ))
                result_fingerprint_rows.append((
                    level, key, status, currency, confidence, *(
                        metrics[name] for name in (
                            "scenario_count", "pnl_mean", "pnl_standard_deviation",
                            "var_rank_index", "es_tail_count", "value_at_risk_loss",
                            "expected_shortfall_loss", "batch_var_mean",
                            "batch_var_standard_error", "batch_es_mean",
                            "batch_es_standard_error", "var_stability_difference",
                            "es_stability_difference", "var_stability_threshold",
                            "es_stability_threshold", "stability_status",
                        )
                    ), digest,
                ))
                for batch in batch_metrics:
                    if status == "UNSUPPORTED_ACTIVE":
                        batch_digest = None
                    else:
                        first = int(batch["first_scenario"]) - 1
                        batch_stream = stream[first:first + int(batch["scenario_count"])]
                        batch_digest = _pnl_stream_fingerprint(
                            identity, batch_stream, int(batch["first_scenario"]),
                        )
                    batch_rows.append((
                        monte_carlo_run_id, level, key, status, currency, confidence,
                        batch["batch_index"], batch["scenario_count"], batch["pnl_mean"],
                        batch["pnl_standard_deviation"], batch["var_rank_index"], batch["es_tail_count"],
                        batch["value_at_risk_loss"], batch["expected_shortfall_loss"], batch_digest,
                    ))
    connection.executemany(
        "INSERT INTO monte_carlo_var_es VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        result_rows,
    )
    connection.executemany(
        "INSERT INTO monte_carlo_risk_batch_diagnostics VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        batch_rows,
    )
    passed.add("var_es_reconciliation")
    observations["var_es_reconciliation"] = "72 results and 720 batch diagnostics reconcile to empirical ranks"

    expected_counts = (
        ("monte_carlo_risk_inputs", 44),
        ("monte_carlo_factor_loadings", 9409),
        ("monte_carlo_factorization_eigenvalues", 97),
        ("monte_carlo_risk_group_coverage", 18),
        ("monte_carlo_var_es", 72),
        ("monte_carlo_risk_batch_diagnostics", 720),
        ("monte_carlo_aggregation_reconciliation", 10),
    )
    observed_counts = tuple(
        (table, int(connection.execute(
            f"SELECT COUNT(*) FROM {table} WHERE monte_carlo_run_id = ?", (monte_carlo_run_id,),
        ).fetchone()[0]))
        for table, _ in expected_counts
    )
    if observed_counts != expected_counts:
        raise ControlFailure("output_reconciliation", f"Output counts differ: {observed_counts}")
    passed.add("output_reconciliation")
    observations["output_reconciliation"] = f"Output record counts={observed_counts}"

    factor_return_digest = factor_return_fingerprint
    input_fingerprints = [
        (name, row["record_count"], row["content_fingerprint"], row["presence_status"])
        for name, row in sorted(input_rows.items())
    ]
    loading_digest = _fingerprint_array(
        "STAGE5F-LOADINGS-V1", factor_ids, factorization.loadings,
    )
    eigen_digest = _fingerprint_float_rows(
        "STAGE5F-EIGENVALUES-V1",
        {"order": "DESCENDING", "tolerance": factorization.tolerance},
        zip(
            factorization.raw_eigenvalues.tolist(),
            factorization.effective_eigenvalues.tolist(),
            factorization.cluster_ids.tolist(),
            factorization.pivot_ordinals.tolist(),
            strict=True,
        ),
    )
    complete_fingerprint = _fingerprint_float_rows(
        "STAGE5F-COMPLETE-RUN-V1",
        {
            "configuration_hash": config.configuration_hash,
            "source_run_ids": {
                name: source[name] for name in (
                    "volatility_run_id", "parametric_run_id", "valuation_run_id",
                    "exposure_run_id", "replay_run_id", "historical_risk_run_id",
                )
            },
            "inputs": input_fingerprints,
            "runtime_fingerprint": _runtime_metadata()[3],
            "seed": config.seed,
            "generator": config.random_number_generator,
            "normal_transform": config.normal_transform,
            "tile_size": config.simulation_tile_size,
            "adjusted_covariance_fingerprint": adjusted_covariance_fingerprint,
            "factorization_tolerance_scaled": factorization.tolerance,
            "loading_fingerprint": loading_digest,
            "eigenvalue_fingerprint": eigen_digest,
            "factor_return_fingerprint": factor_return_digest,
            "pnl_fingerprints": sorted(
                (level, key, currency, digest)
                for (level, key, currency), digest in pnl_fingerprints.items()
            ),
            "batch_diagnostics": sorted(
                tuple(row[1:]) for row in batch_rows
            ),
            "aggregation_reconciliation": sorted(
                tuple(row[1:]) for row in aggregation_rows
            ),
        },
        result_fingerprint_rows,
    )
    passed.add("simulation_stability")
    observations["simulation_stability"] = (
        "No unstable result keys" if not unstable
        else f"{len(unstable)} unstable result keys; details={unstable}"
    )
    return {
        "adjusted_covariance_fingerprint": adjusted_covariance_fingerprint,
        "factor_return_fingerprint": factor_return_digest,
        "complete_run_fingerprint": complete_fingerprint,
        "maximum_eigenvalue_adjustment": float(np.max(np.abs(
            factorization.raw_eigenvalues - factorization.effective_eigenvalues,
        ))),
        "maximum_covariance_reconstruction_error": factorization.reconstruction_error,
        "factorization_tolerance_scaled": factorization.tolerance,
        "unstable_result_count": len(unstable),
    }


def run_monte_carlo_risk(
    connection: sqlite3.Connection,
    monte_carlo_run_id: str,
    volatility_run_id: str,
    config: Stage5FConfig,
    *,
    rerun_version: int = 0,
    rerun_reason: str | None = None,
    completed_at: datetime | None = None,
) -> MonteCarloRiskRunSummary:
    """Run Stage 5F in one write transaction and preserve controlled failure evidence."""
    _validate_config(config)
    if any(not isinstance(value, str) or not value.strip() for value in (monte_carlo_run_id, volatility_run_id)):
        raise ValueError("Monte Carlo and volatility run IDs must be non-empty strings")
    if monte_carlo_run_id == volatility_run_id:
        raise ValueError("Monte Carlo run ID must differ from the Stage 5E run ID")
    if isinstance(rerun_version, bool) or not isinstance(rerun_version, int) or rerun_version < 0:
        raise ValueError("rerun_version must be a non-negative integer")
    if rerun_version > 0 and (not isinstance(rerun_reason, str) or not rerun_reason.strip()):
        raise ValueError("An explicit rerun requires a reason")
    if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise ValueError("Stage 5F requires SQLite foreign key enforcement")
    if connection.in_transaction:
        raise ValueError("Stage 5F requires a connection without an active transaction")
    timestamp = completed_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    stamp = timestamp.isoformat()

    connection.execute("BEGIN IMMEDIATE")
    try:
        prior_success = connection.execute(
            """SELECT MAX(rerun_version) FROM monte_carlo_risk_run_summary
               WHERE requested_volatility_run_id = ? AND configuration_hash = ?
                 AND run_status = 'SUCCESS'""",
            (volatility_run_id, config.configuration_hash),
        ).fetchone()[0]
        expected_version = 0 if prior_success is None else int(prior_success) + 1
        if rerun_version != expected_version:
            raise ValueError(f"Duplicate or invalid execution key; expected rerun_version {expected_version}")

        source = _one(
            connection,
            "SELECT * FROM volatility_forecast_run_summary WHERE volatility_run_id = ?",
            (volatility_run_id,),
        )
        parametric_id = source["parametric_run_id"] if source else None
        lineage = tuple(source[name] for name in (
            "valuation_run_id", "exposure_run_id", "replay_run_id", "historical_risk_run_id",
        )) if source else (None, None, None, None)
        if monte_carlo_run_id in (parametric_id, *lineage):
            raise ValueError("Monte Carlo run ID must differ from every upstream run ID")
        try:
            connection.execute(
                """INSERT INTO monte_carlo_risk_run_summary (
                    monte_carlo_run_id, requested_volatility_run_id, volatility_run_id,
                    parametric_run_id, valuation_run_id, exposure_run_id, replay_run_id,
                    historical_risk_run_id, configuration_version, configuration_hash,
                    configuration_snapshot, simulation_method, simulation_count, seed,
                    random_number_generator, normal_transform, simulation_tile_size,
                    factorization_method, eigenvalue_order, factorization_tolerance,
                    valuation_date, forecast_horizon, forecast_horizon_unit,
                    rerun_version, rerun_reason, run_status, started_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1,
                          'BUSINESS_DAY', ?, ?, 'RUNNING', ?)""",
                (
                    monte_carlo_run_id, volatility_run_id,
                    volatility_run_id if source else None, parametric_id, *lineage,
                    config.configuration_version, config.configuration_hash,
                    config.configuration_snapshot, "ZERO_MEAN_MULTIVARIATE_NORMAL",
                    config.simulation_count, config.seed, config.random_number_generator,
                    config.normal_transform, config.simulation_tile_size,
                    config.factorization_method, "DESCENDING", config.factorization_tolerance,
                    config.stage5e.stage5d.stage5c.valuation_date.isoformat(),
                    rerun_version, rerun_reason, stamp,
                ),
            )
        except sqlite3.IntegrityError as error:
            raise ValueError("Duplicate or invalid Monte Carlo run identity or execution key") from error

        passed: set[str] = set()
        observations: dict[str, str] = {}
        calculation: dict[str, object] | None = None
        failure: ControlFailure | None = None
        input_rows: dict[str, dict[str, object]] = {}
        try:
            _, input_rows = _capture_inputs(
                connection, monte_carlo_run_id, volatility_run_id, source, config,
            )
        except ControlFailure as error:
            failure = error

        if failure is None:
            connection.execute("SAVEPOINT stage5f_calculation")
            try:
                if source is None:
                    raise ControlFailure("source_run_eligibility", "Stage 5E run is missing")
                calculation = _calculate(
                    connection, monte_carlo_run_id, source, input_rows, config, passed, observations,
                )
            except ControlFailure as error:
                failure = error
                connection.execute("ROLLBACK TO SAVEPOINT stage5f_calculation")
            finally:
                connection.execute("RELEASE SAVEPOINT stage5f_calculation")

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
                monte_carlo_run_id, name, "BLOCKING", status, CONTROL_EXPECTATIONS[name],
                observed, None if ok else observed, stamp,
            ))
            failures += int(not ok)

        if failure is not None:
            warning_status = "NOT_EVALUATED"
            warning_observed = "Not evaluated because the run failed a blocking control"
            warning_exception = warning_observed
            warning_count = 0
        else:
            unstable_count = int(calculation["unstable_result_count"]) if calculation else 0
            warning_status = "WARN" if unstable_count else "PASS"
            warning_observed = observations.get("simulation_stability", "reconciled")
            warning_exception = warning_observed if unstable_count else None
            warning_count = int(bool(unstable_count))
        controls.append((
            monte_carlo_run_id, "simulation_stability", "WARNING", warning_status,
            CONTROL_EXPECTATIONS["simulation_stability"], warning_observed,
            warning_exception, stamp,
        ))
        connection.executemany(
            "INSERT INTO monte_carlo_risk_control_results VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            controls,
        )

        run_status = "FAILED" if failure is not None else "SUCCESS"
        coverage_status = "FAILED" if failure is not None else str(source["coverage_status"])
        if calculation is None:
            version, numpy_version, metadata_json, runtime_hash = (None, None, None, None)
            update_values = (
                run_status, coverage_status, stamp, failures, warning_count, 0,
                None, None, None, None, None, None, None, None, None,
                None,
                monte_carlo_run_id,
            )
        else:
            version, numpy_version, metadata_json, runtime_hash = _runtime_metadata()
            update_values = (
                run_status, coverage_status, stamp, failures, warning_count, 1,
                calculation["adjusted_covariance_fingerprint"],
                calculation["factor_return_fingerprint"],
                calculation["complete_run_fingerprint"],
                calculation["maximum_eigenvalue_adjustment"],
                calculation["maximum_covariance_reconstruction_error"],
                calculation["factorization_tolerance_scaled"],
                version, numpy_version, metadata_json, runtime_hash,
                monte_carlo_run_id,
            )
        connection.execute(
            """UPDATE monte_carlo_risk_run_summary SET run_status = ?, coverage_status = ?,
               completed_at = ?, blocking_control_count = ?, warning_control_count = ?,
               is_reconciled = ?, adjusted_covariance_fingerprint = ?,
               factor_return_fingerprint = ?, complete_run_fingerprint = ?,
               maximum_eigenvalue_adjustment = ?, maximum_covariance_reconstruction_error = ?,
               factorization_tolerance_scaled = ?, python_version = ?, numpy_version = ?, runtime_metadata_json = ?,
               runtime_fingerprint = ? WHERE monte_carlo_run_id = ?""",
            update_values,
        )
        reconciled = connection.execute(
            "SELECT counts_reconcile FROM monte_carlo_risk_run_reconciliation WHERE monte_carlo_run_id = ?",
            (monte_carlo_run_id,),
        ).fetchone()
        if reconciled is None or reconciled[0] != 1:
            raise ValueError("Persisted Monte Carlo run does not reconcile")
        connection.execute("COMMIT")
    except Exception:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    return MonteCarloRiskRunSummary(
        monte_carlo_run_id, run_status, coverage_status, failures, warning_count, failure is None,
    )
