"""One-day delta-normal VaR and Expected Shortfall for supported forwards."""

from __future__ import annotations

import math
import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from statistics import NormalDist
from typing import Mapping, Sequence

import numpy as np
from numpy.typing import NDArray

from commodity_analytics.parametric_controls import (
    CONTROL_NAMES, DATASETS, MARKET_DATASETS, ControlFailure, fingerprint, require, source_rows,
)
from commodity_analytics.parametric_models import ParametricRiskRunSummary
from commodity_analytics.pnl_controls import PnlReplayInputs, collect_pnl_preflight
from commodity_analytics.pnl_replay import _input_provenance, _make_scenarios
from commodity_analytics.risk_controls import HistoricalRiskInputs, collect_historical_risk_inputs
from commodity_analytics.stage5d_config import Stage5DConfig


def sample_covariance(returns: NDArray[np.float64]) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Return factor means and centred, unbiased sample covariance."""
    data = np.asarray(returns, dtype=np.float64)
    if data.ndim != 2 or data.shape[0] < 2 or data.shape[1] < 1:
        raise ValueError("Factor returns must be a matrix with at least two observations")
    if not np.isfinite(data).all():
        raise ValueError("Factor returns must be finite")
    means = data.mean(axis=0)
    centred = data - means
    covariance = centred.T @ centred / (data.shape[0] - 1)
    if not np.isfinite(covariance).all():
        raise ValueError("Sample covariance must be finite")
    return means, covariance


def calculate_parametric_var_es(
    coefficients: NDArray[np.float64],
    covariance: NDArray[np.float64],
    confidence: float,
    matrix_tolerance: float = 1e-12,
) -> tuple[float, float, float, float]:
    """Return variance, standard deviation, VaR loss and ES loss."""
    vector = np.asarray(coefficients, dtype=np.float64)
    matrix = np.asarray(covariance, dtype=np.float64)
    if (
        vector.ndim != 1
        or matrix.shape != (len(vector), len(vector))
        or not np.isfinite(vector).all()
        or not np.isfinite(matrix).all()
        or not 0 < confidence < 1
        or not math.isfinite(matrix_tolerance)
        or matrix_tolerance <= 0
    ):
        raise ValueError("Invalid coefficients, covariance, confidence or tolerance")
    contributions = vector[:, None] * matrix * vector[None, :]
    variance = float(contributions.sum())
    scale = max(1.0, float(np.abs(contributions).sum()))
    if not math.isfinite(variance) or variance < -matrix_tolerance * scale:
        raise ValueError("Parametric P&L variance is materially negative or non-finite")
    variance = max(0.0, variance)
    sigma = math.sqrt(variance)
    normal = NormalDist()
    z = normal.inv_cdf(confidence)
    if z < 0:
        raise ValueError("Loss-positive delta-normal risk requires confidence at least 50%")
    var = z * sigma
    es = math.exp(-0.5 * z * z) / math.sqrt(2 * math.pi) / (1 - confidence) * sigma
    return variance, sigma, var, es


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


def _close(left: float, right: float, config: Stage5DConfig) -> bool:
    return (
        math.isfinite(left)
        and math.isfinite(right)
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


def _provenance(
    connection: sqlite3.Connection,
    parametric_run_id: str,
    ids: tuple[str, str, str, str],
    config: Stage5DConfig,
) -> None:
    start = config.stage5c.historical_start_date.isoformat()
    end = config.stage5c.historical_end_date.isoformat()
    for dataset in DATASETS:
        source_id = _source_id(dataset, ids)
        owner_table, owner_column = (
            ("historical_risk_run_summary", "policy_version")
            if dataset.startswith("historical_risk")
            else ("pnl_run_summary", "policy_version")
            if dataset.startswith("pnl_") or dataset == "contract_pnl_results"
            else ("exposure_run_summary", "policy_version")
            if dataset.startswith("exposure_") or dataset == "contract_exposures"
            else ("valuation_runs", "configuration_version")
            if dataset.startswith("valuation_") or dataset in ("run_manifest", "validation_results")
            else (None, None)
        )
        owner_version = None
        if owner_table is not None:
            owner = connection.execute(
                f"SELECT {owner_column} FROM {owner_table} WHERE run_id = ?", (source_id,),
            ).fetchone()
            owner_version = str(owner[0]) if owner is not None else None
        columns = [row[1] for row in connection.execute(f"PRAGMA table_info({dataset})")]
        version_columns = [columns.index(name) for name in (
            "generator_version", "policy_version", "configuration_version",
            "source_version", "calendar_version", "coverage_policy_version",
        ) if name in columns]
        seed_column = columns.index("seed_id") if "seed_id" in columns else None
        versions: set[str] = set()
        seeds: set[int] = set()

        def capture():
            for row in source_rows(connection, dataset, source_id, start, end, config.stage5c.portfolio_id):
                versions.update(str(row[index]) for index in version_columns if row[index] is not None)
                if seed_column is not None and row[seed_column] is not None:
                    seeds.add(int(row[seed_column]))
                yield row

        count, digest = fingerprint(capture())
        required = {
            "run_manifest", "valuation_runs", "valuation_run_summary", "contracts",
            "exposure_run_summary", "contract_exposures", "exposure_aggregations",
            "pnl_run_summary", "pnl_run_inputs", "pnl_scenarios", "contract_pnl_results",
            "pnl_aggregations", "historical_risk_run_summary", "historical_risk_inputs",
            "historical_risk_group_coverage", "calendar", "forward_curves", "fx_rates", "markets",
        }
        missing = count == 0 and dataset in required
        historical_dataset = (
            dataset in MARKET_DATASETS
            or dataset.startswith("pnl_")
            or dataset == "contract_pnl_results"
            or dataset.startswith("historical_risk")
        )
        date_start = start if historical_dataset else config.stage5c.valuation_date.isoformat()
        date_end = end if historical_dataset else config.stage5c.valuation_date.isoformat()
        if dataset == "markets":
            date_start = date_end = None
        if dataset == "contracts":
            recorded_source_id = None
            selection_scope = f"portfolio_id={config.stage5c.portfolio_id}"
        elif dataset in MARKET_DATASETS:
            recorded_source_id = None
            selection_scope = "all markets" if dataset == "markets" else f"window={start}..{end}"
        else:
            recorded_source_id = source_id
            selection_scope = f"run_id={source_id}"
        connection.execute(
            """INSERT INTO parametric_risk_inputs
               (parametric_run_id, dataset_name, source_run_id, selection_scope, start_date, end_date,
                source_version, seed_id, record_count, content_fingerprint, presence_status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (parametric_run_id, dataset, recorded_source_id, selection_scope, date_start, date_end,
             ",".join(sorted(versions)) if versions else owner_version or "UNVERSIONED",
             next(iter(seeds)) if len(seeds) == 1 else None,
             None if missing else count, None if missing else digest,
             "MISSING" if missing else "PRESENT"),
        )


def _check_prior_provenance(connection: sqlite3.Connection, run_id: str) -> None:
    mismatch = connection.execute(
        """SELECT current.dataset_name
           FROM parametric_risk_run_summary AS current_run
           JOIN parametric_risk_run_summary AS prior
             ON prior.requested_valuation_run_id = current_run.requested_valuation_run_id
            AND prior.requested_exposure_run_id = current_run.requested_exposure_run_id
            AND prior.requested_replay_run_id = current_run.requested_replay_run_id
            AND prior.requested_historical_risk_run_id = current_run.requested_historical_risk_run_id
            AND prior.run_status = 'SUCCESS'
           JOIN parametric_risk_inputs AS current
             ON current.parametric_run_id = current_run.parametric_run_id
           LEFT JOIN parametric_risk_inputs AS previous
             ON previous.parametric_run_id = prior.parametric_run_id
            AND previous.dataset_name = current.dataset_name
           WHERE current_run.parametric_run_id = ?
             AND (previous.dataset_name IS NULL
               OR current.presence_status <> previous.presence_status
               OR current.content_fingerprint IS NOT previous.content_fingerprint
               OR current.record_count IS NOT previous.record_count)
           LIMIT 1""",
        (run_id,),
    ).fetchone()
    require(mismatch is None, "input_provenance_integrity",
            f"Upstream data changed under the same run identity: {mismatch[0] if mismatch else ''}")


def _check_sources(
    connection: sqlite3.Connection, ids: tuple[str, str, str, str], config: Stage5DConfig,
) -> tuple[PnlReplayInputs, HistoricalRiskInputs, tuple[dict[str, object], ...]]:
    valuation, exposure, replay, historical = ids
    require(len(set(ids)) == 1, "source_run_eligibility", "Upstream run identities differ")
    stage5b_inputs = collect_pnl_preflight(connection, valuation, config.stage5b)
    require(
        all(control["status"] == "PASS" for control in stage5b_inputs.controls),
        "source_run_eligibility", "Stage 4.2 or Stage 5A source preflight failed",
    )
    run = stage5b_inputs.valuation_run
    require(
        run is not None
        and run["portfolio_id"] == config.stage5c.portfolio_id
        and run["valuation_date"] == config.stage5c.valuation_date.isoformat()
        and run["reporting_currency"] == "CHF",
        "source_run_eligibility", "Source portfolio, date or reporting currency differs",
    )
    stage5b = _one(connection, "SELECT * FROM pnl_run_summary WHERE run_id = ?", (replay,))
    stage5c = _one(
        connection, "SELECT * FROM historical_risk_run_summary WHERE run_id = ?", (historical,),
    )
    require(
        stage5b is not None and stage5c is not None
        and stage5b["coverage_status"] in ("FULL", "PARTIAL")
        and stage5c["coverage_status"] == stage5b["coverage_status"]
        and stage5b["policy_version"] == "stage5b-1.0"
        and stage5c["policy_version"] == "stage5c-1.0"
        and stage5b["is_reconciled"] == 1 and stage5c["is_reconciled"] == 1,
        "source_run_eligibility", "Stage 5B or 5C source is missing, failed or unreconciled",
    )
    risk_inputs = collect_historical_risk_inputs(connection, historical, config.stage5c)
    require(
        all(risk_inputs.control_passed.values()) and risk_inputs.group_coverage_reconciles,
        "source_coverage_reconciliation", "Stage 5C source or group coverage does not reconcile",
    )
    for view in ("historical_risk_run_reconciliation", "historical_risk_group_coverage_reconciliation"):
        row = _one(connection, f"SELECT * FROM {view} WHERE run_id = ?", (historical,))
        require(row is not None and row["is_reconciled"] == 1,
                "source_coverage_reconciliation", f"{view} did not reconcile")
    coverage = _rows(
        connection, """SELECT * FROM historical_risk_group_coverage WHERE run_id = ?
        ORDER BY aggregation_level, aggregation_key""", (historical,),
    )
    require(len(coverage) == 18 and all(row["coverage_status"] != "BLOCKED" for row in coverage),
            "source_coverage_reconciliation", "Expected 18 non-blocked coverage groups")
    for row, expected in zip(coverage, sorted(
        risk_inputs.group_coverage, key=lambda x: (x.aggregation_level, x.aggregation_key)
    ), strict=True):
        require(
            all(row[name] == getattr(expected, name) for name in (
                "aggregation_level", "aggregation_key", "coverage_status", "member_contract_count",
                "active_risk_bearing_count", "valued_active_count", "unsupported_active_count",
                "blocked_active_count", "excluded_inactive_count", "out_of_scope_valued_count",
            )) and row["coverage_policy_version"] == "stage5c-coverage-1.0",
            "source_coverage_reconciliation", "Stage 5C.1 coverage snapshot differs from source membership",
        )
    old_inputs = _rows(connection, "SELECT * FROM pnl_run_inputs WHERE run_id = ?", (replay,))
    expected_inputs = _input_provenance(replay, config.stage5b, stage5b_inputs)
    require(
        {str(r["dataset_name"]): dict(r) for r in old_inputs}
        == {str(r["dataset_name"]): dict(r) for r in expected_inputs},
        "input_provenance_integrity", "Stage 5B source fingerprints have changed",
    )
    historical_inputs = _rows(connection, "SELECT * FROM historical_risk_inputs WHERE run_id = ?", (historical,))
    require(
        {str(r["dataset_name"]): dict(r) for r in historical_inputs}
        == {str(r["dataset_name"]): dict(r) for r in risk_inputs.inputs},
        "input_provenance_integrity", "Stage 5C source fingerprints have changed",
    )
    return stage5b_inputs, risk_inputs, coverage


_DIMENSIONS = {
    "PORTFOLIO": "portfolio_id",
    "BOOK": "book_id",
    "COMMODITY": "commodity",
    "MARKET": "market_id",
    "DIRECTION": "direction",
    "CONTRACT_STATUS": "contract_status",
}


def _factor_panel(
    connection: sqlite3.Connection, replay_id: str, inputs: PnlReplayInputs, config: Stage5DConfig,
) -> tuple[list[str], NDArray[np.float64], list[dict[str, object]]]:
    names = [f"{market}:{rank}" for market in config.stage5b.markets
             for rank in range(1, config.stage5b.forward_ranks + 1)]
    factors = [*names, "EUR_CHF"]
    stored = _rows(connection, "SELECT * FROM pnl_scenarios WHERE run_id = ? ORDER BY scenario_index", (replay_id,))
    generated = _make_scenarios(config.stage5b, inputs)
    require(len(stored) == len(generated) == 782 and len(factors) == 97,
            "scenario_factor_panel", "Incorrect scenario or factor count")
    panel = np.empty((782, 97), dtype=np.float64)

    def unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate factor {key}")
            result[key] = value
        return result

    for index, (row, scenario) in enumerate(zip(stored, generated, strict=True)):
        try:
            returns = json.loads(str(row["factor_returns_json"]), object_pairs_hook=unique_pairs)
        except (ValueError, TypeError) as error:
            raise ControlFailure("scenario_factor_panel", f"Invalid factor JSON at scenario {index + 1}: {error}") from error
        require(
            isinstance(returns, dict) and set(returns) == set(names)
            and row["scenario_index"] == scenario.scenario_index
            and row["previous_date"] == scenario.previous_date
            and row["scenario_date"] == scenario.scenario_date
            and row["factor_return_count"] == 96 and row["is_reconciled"] == 1,
            "scenario_factor_panel", f"Invalid factor keys or dates at scenario {index + 1}",
        )
        for column, name in enumerate(names):
            value = returns[name]
            require(isinstance(value, (int, float)) and not isinstance(value, bool)
                    and math.isfinite(value) and value == scenario.factor_returns[name],
                    "scenario_factor_panel", f"Invalid or changed factor {name} at scenario {index + 1}")
            panel[index, column] = float(value)
        require(isinstance(row["fx_return"], (int, float))
                and math.isfinite(float(row["fx_return"]))
                and row["fx_return"] == scenario.fx_return,
                "scenario_factor_panel", f"Invalid or changed FX return at scenario {index + 1}")
        panel[index, -1] = float(row["fx_return"])
    return factors, panel, list(stored)


def _sensitivities(
    connection: sqlite3.Connection,
    inputs: PnlReplayInputs,
    coverage: tuple[dict[str, object], ...],
    factors: list[str],
    config: Stage5DConfig,
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64],
           float, dict[str, tuple[int, ...]]]:
    date = config.stage5c.valuation_date.isoformat()
    base_rows = [r for r in inputs.forward_curves if r["valuation_date"] == date]
    fx_rows = [r for r in inputs.fx_rates if r["fx_date"] == date]
    require(len(base_rows) == 96 and len(fx_rows) == 1
            and fx_rows[0]["quote_convention"] == "CHF_PER_EUR",
            "base_market_mapping", "Valuation-date base curves or CHF_PER_EUR rate are incomplete")
    fx = float(fx_rows[0]["rate_chf_per_eur"])
    require(math.isfinite(fx) and fx > 0, "base_market_mapping", "Invalid base FX rate")
    by_month: dict[tuple[str, str], tuple[int, float]] = {}
    factor_index = {name: index for index, name in enumerate(factors)}
    for row in base_rows:
        name = f'{row["market_id"]}:{row["curve_rank"]}'
        require(name in factor_index and name != "EUR_CHF", "base_market_mapping", f"Unknown base factor {name}")
        key = (str(row["market_id"]), str(row["delivery_month"]))
        require(key not in by_month, "base_market_mapping", f"Duplicate base curve mapping {key}")
        by_month[key] = (factor_index[name], float(row["forward_price_eur_mwh"]))
    require(len({index for index, _ in by_month.values()}) == 96,
            "base_market_mapping", "Base curve ranks are incomplete")

    group_index = {(str(row["aggregation_level"]), str(row["aggregation_key"])): index
                   for index, row in enumerate(coverage)}
    contracts = {str(r["contract_id"]): r for r in _rows(
        connection, "SELECT * FROM contracts WHERE portfolio_id = ?", (config.stage5c.portfolio_id,)
    )}
    valuations = {str(r["contract_id"]): r for r in inputs.valuation_contract_results}
    deliveries: dict[str, list[Mapping[str, object]]] = defaultdict(list)
    for row in inputs.valuation_delivery_results:
        deliveries[str(row["contract_id"])].append(row)
    eur = np.zeros((len(coverage), len(factors)), dtype=np.float64)
    quantities = np.zeros_like(eur)
    values = np.zeros(len(coverage), dtype=np.float64)
    members: dict[str, tuple[int, ...]] = {}
    for exposure in inputs.contract_exposures:
        contract_id = str(exposure["contract_id"])
        contract = contracts.get(contract_id)
        valuation = valuations.get(contract_id)
        require(contract is not None and valuation is not None,
                "valuation_exposure_reconciliation", f"Missing contract or valuation {contract_id}")
        keys = [(level, str(exposure[field])) for level, field in _DIMENSIONS.items()]
        require(all(key in group_index for key in keys), "source_coverage_reconciliation",
                f"Contract {contract_id} has a group missing from Stage 5C")
        groups = tuple(group_index[key] for key in keys)
        members[contract_id] = groups
        require(exposure["outcome_status"] == valuation["outcome_status"],
                "valuation_exposure_reconciliation", f"Outcome mismatch for {contract_id}")
        if exposure["outcome_status"] != "VALUED":
            continue
        require(
            contract["contract_type"] == "FIXED_PRICE_FORWARD"
            and contract["risk_inclusion_flag"] == 1 and contract["valuation_inclusion_flag"] == 1
            and contract["contract_status"] == "OPEN" and contract["delivery_status"] == "PRE_DELIVERY"
            and bool(deliveries[contract_id]),
            "valuation_exposure_reconciliation", f"Unsupported or inactive valued contract {contract_id}",
        )
        contract_value = 0.0
        contract_mwh = 0.0
        for delivery in deliveries[contract_id]:
            key = (str(delivery["market_id"]), str(delivery["delivery_month"]))
            require(key in by_month, "base_market_mapping", f"Missing delivery mapping {key}")
            index, price = by_month[key]
            sign = int(delivery["direction_sign"])
            quantity = float(delivery["quantity_mwh"])
            fixed = float(delivery["fixed_price_eur_mwh"])
            component = sign * quantity * (price - fixed)
            require(
                math.isfinite(price) and price > 0 and math.isfinite(quantity) and quantity > 0
                and sign == (1 if contract["direction"] == "BUY" else -1)
                and key[0] == contract["market_id"]
                and _close(float(delivery["forward_price_eur_mwh"]), price, config)
                and _close(float(delivery["fx_rate_chf_per_eur"]), fx, config)
                and _close(float(delivery["value_eur"]), component, config)
                and _close(float(delivery["value_chf"]), component * fx, config),
                "valuation_exposure_reconciliation", f"Invalid delivery component for {contract_id}",
            )
            contract_value += component
            contract_mwh += sign * quantity
            for group in groups:
                eur[group, index] += sign * quantity * price
                quantities[group, index] += sign * quantity
        require(
            _close(contract_value, float(valuation["total_value_eur"]), config)
            and _close(contract_value * fx, float(valuation["total_value_chf"]), config)
            and _close(contract_value, float(exposure["net_value_eur"]), config)
            and _close(contract_value * fx, float(exposure["net_value_chf"]), config)
            and _close(contract_mwh, float(exposure["net_mwh"]), config),
            "valuation_exposure_reconciliation", f"Valuation or MWh mismatch for {contract_id}",
        )
        for group in groups:
            values[group] += contract_value
    require(set(valuations) == set(members), "valuation_exposure_reconciliation",
            "Valuation and exposure contract populations differ")
    chf = eur * fx
    chf[:, -1] = values * fx
    require(np.isfinite(eur).all() and np.isfinite(chf).all() and np.isfinite(values).all(),
            "sensitivity_reconciliation", "Non-finite sensitivity")
    for level in _DIMENSIONS:
        rows = [i for i, row in enumerate(coverage) if row["aggregation_level"] == level]
        portfolio = group_index[("PORTFOLIO", config.stage5c.portfolio_id)]
        require(
            np.allclose(eur[rows].sum(axis=0), eur[portfolio],
                        rtol=config.relative_tolerance, atol=config.absolute_tolerance)
            and np.allclose(chf[rows].sum(axis=0), chf[portfolio],
                            rtol=config.relative_tolerance, atol=config.absolute_tolerance),
            "sensitivity_reconciliation", f"Group sensitivities do not reconcile for {level}",
        )
    return eur, chf, quantities, fx, members


def _replay_checks(
    connection: sqlite3.Connection,
    replay_id: str,
    inputs: PnlReplayInputs,
    risk_inputs: HistoricalRiskInputs,
    coverage: tuple[dict[str, object], ...],
    members: dict[str, tuple[int, ...]],
    eur: NDArray[np.float64],
    chf: NDArray[np.float64],
    panel: NDArray[np.float64],
    fx: float,
    config: Stage5DConfig,
) -> tuple[tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]], str]:
    group_index = {(str(row["aggregation_level"]), str(row["aggregation_key"])): index
                   for index, row in enumerate(coverage)}
    by_contract = {str(r["contract_id"]): str(r["outcome_status"]) for r in inputs.contract_exposures}
    sums_eur = np.zeros((len(coverage), len(panel)))
    sums_chf = np.zeros_like(sums_eur)
    counts = np.zeros((len(coverage), len(panel)), dtype=np.int64)
    seen = 0
    for scenario, contract_id, outcome, pnl_eur, pnl_chf in connection.execute(
        """SELECT scenario_index, contract_id, outcome_status, pnl_eur, pnl_chf
           FROM contract_pnl_results WHERE run_id = ? ORDER BY scenario_index, contract_id""",
        (replay_id,),
    ):
        contract_id = str(contract_id)
        require(contract_id in members and 1 <= scenario <= len(panel)
                and outcome == by_contract[contract_id],
                "linearized_replay_reconciliation", "Replay contract population or status differs")
        if outcome == "VALUED":
            require(pnl_eur is not None and pnl_chf is not None
                    and math.isfinite(pnl_eur) and math.isfinite(pnl_chf),
                    "linearized_replay_reconciliation", "Invalid valued contract P&L")
        else:
            require(pnl_eur is None and pnl_chf is None,
                    "linearized_replay_reconciliation", "Non-valued contract has numeric P&L")
        for group in members[contract_id]:
            counts[group, scenario - 1] += 1
            if outcome == "VALUED":
                sums_eur[group, scenario - 1] += pnl_eur
                sums_chf[group, scenario - 1] += pnl_chf
        seen += 1
    require(seen == len(panel) * len(members), "linearized_replay_reconciliation",
            "Replay does not contain every contract for every scenario")
    exact = np.empty_like(sums_chf)
    exact_eur = np.empty_like(sums_eur)
    present: set[tuple[int, int]] = set()
    for row in risk_inputs.aggregations:
        key = (str(row["aggregation_level"]), str(row["aggregation_key"]))
        require(key in group_index, "linearized_replay_reconciliation", "Unexpected replay group")
        group = group_index[key]
        scenario = int(row["scenario_index"]) - 1
        require(0 <= scenario < len(panel) and (group, scenario) not in present,
                "linearized_replay_reconciliation", "Duplicate or invalid replay group/scenario")
        present.add((group, scenario))
        value_eur, value_chf = float(row["pnl_eur"]), float(row["pnl_chf"])
        require(
            counts[group, scenario] == int(row["contract_count"])
            and _close(sums_eur[group, scenario], value_eur, config)
            and _close(sums_chf[group, scenario], value_chf, config),
            "linearized_replay_reconciliation", f"Contract/group P&L differs for {key} scenario {scenario + 1}",
        )
        exact[group, scenario] = value_chf
        exact_eur[group, scenario] = value_eur
    require(len(present) == len(panel) * len(coverage),
            "linearized_replay_reconciliation", "Replay group/scenario panel is incomplete")
    commodity = eur @ panel.T
    linear = chf @ panel.T
    interaction = fx * commodity * panel[:, -1]
    residual = exact - linear - interaction
    require(np.isfinite(residual).all(), "interaction_reconciliation", "Non-finite CHF residual")
    tolerances = config.absolute_tolerance + config.relative_tolerance * np.maximum.reduce(
        (np.abs(exact), np.abs(linear), np.abs(interaction))
    )
    worst_excess = np.abs(residual) - tolerances
    bad_group, bad_scenario = np.unravel_index(int(np.argmax(worst_excess)), residual.shape)
    if worst_excess[bad_group, bad_scenario] > 0:
        group = coverage[bad_group]
        raise ControlFailure(
            "interaction_reconciliation",
            f'{group["aggregation_level"]}:{group["aggregation_key"]}, scenario {bad_scenario + 1}, '
            f'residual {residual[bad_group, bad_scenario]}, tolerance {tolerances[bad_group, bad_scenario]}',
        )
    worst_group, worst_scenario = np.unravel_index(int(np.argmax(np.abs(residual))), residual.shape)
    worst = coverage[worst_group]
    evidence = (
        f'{worst["aggregation_level"]}:{worst["aggregation_key"]}, scenario {worst_scenario + 1}, '
        f'max_abs_residual {abs(residual[worst_group, worst_scenario])}, '
        f'tolerance {tolerances[worst_group, worst_scenario]}'
    )
    for group, row in enumerate(coverage):
        status = row["coverage_status"]
        for scenario in range(len(panel)):
            require(_close(exact_eur[group, scenario], commodity[group, scenario], config),
                    "linearized_replay_reconciliation",
                    f"EUR linear replay mismatch for group {group}, scenario {scenario + 1}")
            if status in ("UNSUPPORTED_ACTIVE", "EXCLUDED_INACTIVE", "NO_ACTIVE_EXPOSURE"):
                require(_close(exact[group, scenario], 0.0, config)
                        and _close(exact_eur[group, scenario], 0.0, config),
                        "output_coverage_reconciliation", "Unmeasured or inactive group has valued replay P&L")
    return (exact, linear, interaction, residual), evidence


def _persist_outputs(
    connection: sqlite3.Connection,
    run_id: str,
    replay_id: str,
    historical_id: str,
    inputs: PnlReplayInputs,
    coverage: tuple[dict[str, object], ...],
    factors: list[str],
    panel: NDArray[np.float64],
    eur: NDArray[np.float64],
    chf: NDArray[np.float64],
    quantities: NDArray[np.float64],
    fx: float,
    diagnostic: tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]],
    config: Stage5DConfig,
) -> float:
    try:
        means, covariance = sample_covariance(panel)
        eigenvalues = np.linalg.eigvalsh(covariance)
    except (ValueError, np.linalg.LinAlgError) as error:
        raise ControlFailure("sample_covariance_integrity", str(error)) from error
    scale = max(1.0, float(np.linalg.norm(covariance, ord=2)))
    require(
        np.isfinite(eigenvalues).all()
        and np.allclose(covariance, covariance.T, rtol=0, atol=config.matrix_tolerance * scale)
        and np.all(np.diag(covariance) >= -config.matrix_tolerance * scale)
        and float(eigenvalues[0]) >= -config.matrix_tolerance * scale,
        "sample_covariance_integrity",
        "Sample covariance is asymmetric, non-finite or materially non-positive-semidefinite",
    )
    base_prices = {
        f'{row["market_id"]}:{row["curve_rank"]}': float(row["forward_price_eur_mwh"])
        for row in inputs.forward_curves
        if row["valuation_date"] == config.stage5c.valuation_date.isoformat()
    }
    for i, factor in enumerate(factors):
        market, rank = (factor.split(":") if factor != "EUR_CHF" else (None, None))
        connection.execute(
            "INSERT INTO parametric_risk_factors VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, factor, i + 1, "FX" if market is None else "COMMODITY",
             market, int(rank) if rank is not None else None,
             fx if market is None else base_prices[factor], float(means[i])),
        )
    connection.executemany(
        "INSERT INTO parametric_factor_covariance VALUES (?, ?, ?, ?)",
        ((run_id, i + 1, j + 1, float(covariance[i, j]))
         for i in range(len(factors)) for j in range(i, len(factors))),
    )
    exact, linear, interaction, residual = diagnostic
    for group, row in enumerate(coverage):
        level, key, status = str(row["aggregation_level"]), str(row["aggregation_key"]), str(row["coverage_status"])
        connection.execute(
            """INSERT INTO parametric_risk_group_coverage VALUES
               (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (run_id, historical_id, level, key, status, row["coverage_policy_version"],
             row["member_contract_count"], row["active_risk_bearing_count"], row["valued_active_count"],
             row["unsupported_active_count"], row["blocked_active_count"], row["excluded_inactive_count"],
             row["out_of_scope_valued_count"]),
        )
        unsupported = status == "UNSUPPORTED_ACTIVE"
        inactive = status in ("EXCLUDED_INACTIVE", "NO_ACTIVE_EXPOSURE")
        for i, factor in enumerate(factors):
            connection.execute(
                "INSERT INTO parametric_group_sensitivities VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, level, key, status, factor,
                 None if unsupported or factor == "EUR_CHF" else float(quantities[group, i]),
                 None if unsupported else float(eur[group, i]),
                 None if unsupported else float(chf[group, i])),
            )
        for currency, coefficients in (("EUR", eur[group]), ("CHF", chf[group])):
            for confidence in (0.95, 0.99):
                if unsupported:
                    metrics = (None,) * 6
                else:
                    try:
                        variance, sigma, var, es = calculate_parametric_var_es(
                            coefficients, covariance, confidence, config.matrix_tolerance,
                        )
                    except ValueError as error:
                        raise ControlFailure("var_es_formula_reconciliation", str(error)) from error
                    metrics = (variance, sigma, var, es, -var, -es)
                connection.execute(
                    "INSERT INTO parametric_var_es VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (run_id, level, key, status, currency, confidence, 782, *metrics),
                )
        for scenario in range(len(panel)):
            if unsupported:
                amounts = (None,) * 4
            elif inactive:
                amounts = (0.0,) * 4
            else:
                amounts = tuple(float(array[group, scenario]) for array in diagnostic)
            connection.execute(
                "INSERT INTO parametric_interaction_scenarios VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, replay_id, level, key, status, scenario + 1, *amounts),
            )
        if unsupported:
            stats = (None,) * 7
            evaluated = 0
        elif inactive:
            stats = (0.0,) * 7
            evaluated = 782
        else:
            sample_exact, sample_linear, sample_interaction = exact[group], linear[group], interaction[group]
            variance_exact = float(np.var(sample_exact, ddof=1))
            variance_linear = float(np.var(sample_linear, ddof=1))
            variance_interaction = float(np.var(sample_interaction, ddof=1))
            covariance_li = float(np.cov(sample_linear, sample_interaction, ddof=1)[0, 1])
            require(
                _close(variance_exact, variance_linear + variance_interaction + 2 * covariance_li, config),
                "interaction_reconciliation", f"Interaction variance identity failed for {level}:{key}",
            )
            stats = (float(np.mean(sample_interaction)), float(np.std(sample_interaction, ddof=1)),
                     float(np.max(np.abs(sample_interaction))), variance_exact, variance_linear,
                     variance_interaction, covariance_li)
            evaluated = 782
        connection.execute(
            "INSERT INTO parametric_interaction_summary VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, level, key, status, 782, evaluated, *stats),
        )
    return float(eigenvalues[0])


def run_parametric_risk(
    connection: sqlite3.Connection,
    parametric_run_id: str,
    valuation_run_id: str,
    exposure_run_id: str,
    replay_run_id: str,
    historical_risk_run_id: str,
    config: Stage5DConfig,
    *,
    rerun_version: int = 0,
    rerun_reason: str | None = None,
    completed_at: datetime | None = None,
) -> ParametricRiskRunSummary:
    """Run Stage 5D against an immutable set of upstream run identities."""
    ids = (valuation_run_id, exposure_run_id, replay_run_id, historical_risk_run_id)
    if any(not isinstance(value, str) or not value.strip() for value in (parametric_run_id, *ids)):
        raise ValueError("Parametric and upstream run IDs must be non-empty strings")
    if parametric_run_id in ids:
        raise ValueError("Parametric run ID must differ from upstream run IDs")
    if isinstance(rerun_version, bool) or not isinstance(rerun_version, int) or rerun_version < 0:
        raise ValueError("rerun_version must be a non-negative integer")
    if rerun_version > 0 and (not isinstance(rerun_reason, str) or not rerun_reason.strip()):
        raise ValueError("An explicit rerun requires a reason")
    if (
        config.configuration_version != "stage5d-1.0"
        or len(config.configuration_hash) != 64
        or config.absolute_tolerance != 1e-9
        or config.relative_tolerance != 1e-10
        or config.matrix_tolerance != 1e-12
        or config.stage5b.stage != "5B"
        or config.stage5b.configuration_version != "stage5b-1.0"
        or config.stage5b.scenario_method != "HISTORICAL_TENOR_SIMPLE_RETURN"
        or config.stage5b.curve_mapping != "CURVE_RANK"
        or config.stage5b.fx_method != "PAIRED_SIMPLE_RETURN"
        or config.stage5b.valuation_method != "UNDISCOUNTED_FORWARD_MARK"
        or config.stage5b.fx_quote_convention != "CHF_PER_EUR"
        or config.stage5b.energy_unit != "MWh"
        or config.stage5b.commodity_price_unit != "EUR/MWh"
        or config.stage5c.stage != "5C"
        or config.stage5c.configuration_version != "stage5c-1.0"
        or config.stage5c.coverage_policy_version != "stage5c-coverage-1.0"
        or config.stage5c.confidence_levels != (0.95, 0.99)
        or config.stage5c.currencies != ("EUR", "CHF")
        or config.stage5c.reporting_currency != "CHF"
        or config.stage5c.portfolio_id != config.stage5b.portfolio_id
        or config.stage5c.valuation_date != config.stage5b.valuation_date
        or config.stage5c.historical_start_date != config.stage5b.historical_start_date
        or config.stage5c.historical_end_date != config.stage5b.historical_end_date
        or config.stage5c.expected_scenarios != 782
        or config.stage5c.expected_aggregation_groups != 18
        or config.stage5b.expected_scenarios != 782
        or config.stage5b.expected_business_dates != 783
        or config.stage5b.markets != ("APN", "APS", "HGG", "AGH")
        or config.stage5b.forward_ranks != 24
    ):
        raise ValueError("Invalid Stage 5D configuration")
    if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise ValueError("Stage 5D requires SQLite foreign key enforcement")
    timestamp = completed_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    timestamp_text = timestamp.isoformat()
    connection.execute("SAVEPOINT stage5d_run")
    try:
        sources = []
        for source_id, table in zip(ids, (
            "valuation_runs", "exposure_run_summary", "pnl_run_summary", "historical_risk_run_summary",
        ), strict=True):
            exists = connection.execute(f"SELECT 1 FROM {table} WHERE run_id = ?", (source_id,)).fetchone()
            sources.append(source_id if exists else None)
        try:
            connection.execute(
                """INSERT INTO parametric_risk_run_summary (
                    parametric_run_id, requested_valuation_run_id, requested_exposure_run_id,
                    requested_replay_run_id, requested_historical_risk_run_id,
                    valuation_run_id, exposure_run_id, replay_run_id, historical_risk_run_id,
                    configuration_version, configuration_hash, rerun_version, rerun_reason,
                    valuation_date, historical_start_date, historical_end_date, run_status, started_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'RUNNING', ?)""",
                (parametric_run_id, *ids, *sources, config.configuration_version,
                 config.configuration_hash, rerun_version, rerun_reason,
                 config.stage5c.valuation_date.isoformat(), config.stage5c.historical_start_date.isoformat(),
                 config.stage5c.historical_end_date.isoformat(), timestamp_text),
            )
        except sqlite3.IntegrityError as error:
            raise ValueError("Duplicate or invalid parametric run identity or execution key") from error
        _provenance(connection, parametric_run_id, ids, config)
        connection.execute("SAVEPOINT stage5d_calculation")
        failure: ControlFailure | None = None
        passed_controls: set[str] = set()
        observations: dict[str, str] = {}
        expectations = {
            "source_run_eligibility": "Matching successful and reconciled Stage 4.2, 5A, 5B and 5C runs",
            "source_coverage_reconciliation": "18 non-blocked Stage 5C.1 coverage groups",
            "input_provenance_integrity": "26 source snapshots and matching upstream fingerprints",
            "scenario_factor_panel": "782 paired observations of 96 commodity factors and one FX factor",
            "base_market_mapping": "96 valuation-date curves and one CHF_PER_EUR rate",
            "valuation_exposure_reconciliation": "Supported valuations reconcile to exposures and deliveries",
            "sensitivity_reconciliation": "Group sensitivities reconcile to the portfolio",
            "sample_covariance_integrity": "Finite symmetric positive-semidefinite sample covariance",
            "linearized_replay_reconciliation": "EUR P&L and contract/group replay reconcile",
            "interaction_reconciliation": "CHF residual and variance identities reconcile within tolerance",
            "var_es_formula_reconciliation": "Zero-mean normal VaR and ES for EUR and CHF at 95% and 99%",
            "output_coverage_reconciliation": "All output counts and coverage rules reconcile",
        }
        try:
            require(all(source is not None for source in sources),
                    "source_run_eligibility", "One or more authoritative upstream runs are missing")
            inputs, risk_inputs, coverage = _check_sources(connection, ids, config)
            _check_prior_provenance(connection, parametric_run_id)
            passed_controls.update(CONTROL_NAMES[:3])
            observations.update({
                "source_run_eligibility": f"valuation={valuation_run_id}, exposure={exposure_run_id}, replay={replay_run_id}, historical={historical_risk_run_id}",
                "source_coverage_reconciliation": f"{len(coverage)} reconciled non-blocked groups",
                "input_provenance_integrity": "26 snapshots; upstream and prior successful fingerprints match",
            })
            factors, panel, _ = _factor_panel(connection, replay_run_id, inputs, config)
            passed_controls.add("scenario_factor_panel")
            observations["scenario_factor_panel"] = f"{panel.shape[0]} observations, {panel.shape[1]} factors"
            eur, chf, quantities, fx, members = _sensitivities(connection, inputs, coverage, factors, config)
            passed_controls.update(("base_market_mapping", "valuation_exposure_reconciliation",
                                    "sensitivity_reconciliation"))
            observations.update({
                "base_market_mapping": f"96 commodity factors, base CHF_PER_EUR={fx}",
                "valuation_exposure_reconciliation": f"{len(members)} contracts reconciled",
                "sensitivity_reconciliation": f"{len(coverage)} groups, {len(factors)} factors",
            })
            diagnostics, interaction_evidence = _replay_checks(
                connection, replay_run_id, inputs, risk_inputs, coverage, members,
                eur, chf, panel, fx, config,
            )
            passed_controls.update(("linearized_replay_reconciliation", "interaction_reconciliation"))
            observations["linearized_replay_reconciliation"] = f"{len(coverage) * len(panel)} group/scenario comparisons"
            observations["interaction_reconciliation"] = interaction_evidence
            minimum_eigenvalue = _persist_outputs(
                connection, parametric_run_id, replay_run_id, historical_risk_run_id,
                inputs, coverage, factors, panel, eur, chf, quantities, fx, diagnostics, config,
            )
            row = _one(
                connection, "SELECT * FROM parametric_risk_run_reconciliation WHERE parametric_run_id = ?",
                (parametric_run_id,),
            )
            require(row is not None and tuple(row[name] for name in (
                "input_count", "factor_count", "covariance_count", "group_count",
                "sensitivity_count", "result_count", "diagnostic_count", "diagnostic_summary_count",
            )) == (26, 97, 4753, 18, 1746, 72, 14076, 18),
                "output_coverage_reconciliation", "Persisted Stage 5D output counts do not reconcile")
            observations["sample_covariance_integrity"] = f"97 factors, minimum eigenvalue={minimum_eigenvalue}"
            observations["var_es_formula_reconciliation"] = "72 coverage-aware currency/confidence result keys"
            observations["output_coverage_reconciliation"] = "26 inputs, 97 factors, 4753 covariances, 18 groups, 1746 sensitivities, 72 risks, 14076 diagnostics"
            passed_controls.update(CONTROL_NAMES)
        except ControlFailure as error:
            failure = error
            connection.execute("ROLLBACK TO SAVEPOINT stage5d_calculation")
        connection.execute("RELEASE SAVEPOINT stage5d_calculation")
        controls = []
        for name in CONTROL_NAMES:
            passed = name in passed_controls and (failure is None or name != failure.control)
            observed = (
                observations[name] if passed else str(failure) if failure and name == failure.control
                else "not evaluated because an earlier control failed"
            )
            controls.append((parametric_run_id, name, "BLOCKING", "PASS" if passed else "FAIL",
                             expectations[name], observed,
                             None if passed else observed, timestamp_text))
        connection.executemany("INSERT INTO parametric_risk_control_results VALUES (?, ?, ?, ?, ?, ?, ?, ?)", controls)
        failures = sum(row[3] == "FAIL" for row in controls)
        status = "FAILED" if failure else "SUCCESS"
        coverage_status = "FAILED" if failure else str(risk_inputs.stage5b_summary["coverage_status"])
        connection.execute(
            """UPDATE parametric_risk_run_summary SET run_status = ?, coverage_status = ?,
               completed_at = ?, blocking_control_count = ?, is_reconciled = ?,
               scenario_count = ?, aggregation_group_count = ?, result_count = ? WHERE parametric_run_id = ?""",
            (status, coverage_status, timestamp_text, failures, int(not failure),
             0 if failure else 782, 0 if failure else 18, 0 if failure else 72, parametric_run_id),
        )
        reconciled = connection.execute(
            "SELECT is_reconciled FROM parametric_risk_run_reconciliation WHERE parametric_run_id = ?",
            (parametric_run_id,),
        ).fetchone()
        if reconciled is None or reconciled[0] != 1:
            raise ValueError("Persisted parametric run does not reconcile")
        connection.execute("RELEASE SAVEPOINT stage5d_run")
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT stage5d_run")
        connection.execute("RELEASE SAVEPOINT stage5d_run")
        raise
    return ParametricRiskRunSummary(parametric_run_id, status, coverage_status, failures, not failure)
