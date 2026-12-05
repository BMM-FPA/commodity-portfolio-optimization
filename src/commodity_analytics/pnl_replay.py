"""Stage 5B one-day historical P&L replay for Stage 4.2-valued contracts."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
import sqlite3
from typing import Mapping, Sequence

from commodity_analytics.pnl_controls import (
    PNL_CONTROL_NAMES,
    PnlReplayInputs,
    collect_pnl_preflight,
)
from commodity_analytics.pnl_models import (
    AggregationLevel,
    ContractPnlResult,
    ControlStatus,
    CoverageStatus,
    HistoricalScenario,
    PnlAggregation,
    PnlControlRecord,
    PnlInputProvenance,
    PnlReplaySummary,
)
from commodity_analytics.stage5b_config import Stage5BConfig


_AGGREGATION_COLUMNS: Mapping[AggregationLevel, tuple[str, str | None]] = {
    "PORTFOLIO": ("portfolio_id", None),
    "BOOK": ("book_id", None),
    "COMMODITY": ("commodity", "commodity"),
    "MARKET": ("market_id", "commodity"),
    "DIRECTION": ("direction", None),
    "CONTRACT_STATUS": ("contract_status", None),
}


def _finite_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _finite_positive(value: object) -> bool:
    return _finite_number(value) and float(value) > 0


def _json_safe(value: object) -> object:
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_safe(item) for item in value]
    return value


def _fingerprint(rows: Sequence[Mapping[str, object]]) -> str:
    payload = json.dumps(
        [_json_safe(row) for row in rows],
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _distinct_source_value(
    rows: Sequence[Mapping[str, object]],
    key: str,
) -> str:
    values = {str(row[key]) for row in rows if row.get(key) is not None}
    if not values:
        return "MISSING"
    if len(values) == 1:
        return values.pop()
    return "MIXED"


def _distinct_seed(rows: Sequence[Mapping[str, object]]) -> int | None:
    values = {row.get("seed_id") for row in rows if row.get("seed_id") is not None}
    if len(values) != 1:
        return None
    value = values.pop()
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _input_provenance(
    run_id: str,
    config: Stage5BConfig,
    inputs: PnlReplayInputs,
) -> tuple[PnlInputProvenance, ...]:
    valuation_date = config.valuation_date.isoformat()
    stage5a_rows = tuple(
        [
            {"record_type": "CONTRACT_EXPOSURE", **row}
            for row in inputs.contract_exposures
        ]
        + [
            {"record_type": "EXPOSURE_AGGREGATION", **row}
            for row in inputs.exposure_aggregations
        ]
    )
    histories = (
        (
            "VALUATION_CONTRACT_RESULTS",
            inputs.valuation_contract_results,
            "policy_version",
            valuation_date,
            valuation_date,
        ),
        (
            "VALUATION_DELIVERY_RESULTS",
            inputs.valuation_delivery_results,
            "policy_version",
            valuation_date,
            valuation_date,
        ),
        (
            "STAGE5A_CONTRACT_EXPOSURES",
            stage5a_rows,
            "run_id",
            valuation_date,
            valuation_date,
        ),
        (
            "HISTORICAL_FORWARD_CURVES",
            inputs.forward_curves,
            "generator_version",
            config.historical_start_date.isoformat(),
            config.historical_end_date.isoformat(),
        ),
        (
            "HISTORICAL_FX_RATES",
            inputs.fx_rates,
            "generator_version",
            config.historical_start_date.isoformat(),
            config.historical_end_date.isoformat(),
        ),
    )
    result: list[PnlInputProvenance] = []
    for dataset_name, rows, version_field, start_date, end_date in histories:
        source_version = _distinct_source_value(rows, version_field)
        if dataset_name == "STAGE5A_CONTRACT_EXPOSURES":
            source_version = (
                str(inputs.stage5a_summary.get("policy_version"))
                if inputs.stage5a_summary is not None
                else "MISSING"
            )
        result.append(
            {
                "run_id": run_id,
                "dataset_name": dataset_name,
                "start_date": start_date,
                "end_date": end_date,
                "source_version": source_version,
                "seed_id": _distinct_seed(rows),
                "record_count": len(rows),
                "content_fingerprint": _fingerprint(rows),
            }
        )
    return tuple(result)


def _make_scenarios(
    config: Stage5BConfig,
    inputs: PnlReplayInputs,
) -> tuple[HistoricalScenario, ...]:
    fx_by_date = {str(row["fx_date"]): row for row in inputs.fx_rates}
    curves_by_key: dict[tuple[str, str, int], Mapping[str, object]] = {}
    for row in inputs.forward_curves:
        curves_by_key[
            (
                str(row["valuation_date"]),
                str(row["market_id"]),
                int(row["curve_rank"]),
            )
        ] = row

    scenarios: list[HistoricalScenario] = []
    for index, (previous_date, scenario_date) in enumerate(
        zip(inputs.calendar_dates, inputs.calendar_dates[1:], strict=False),
        start=1,
    ):
        previous_fx = float(fx_by_date[previous_date]["rate_chf_per_eur"])
        current_fx = float(fx_by_date[scenario_date]["rate_chf_per_eur"])
        fx_return = current_fx / previous_fx - 1.0
        factor_returns: dict[str, float] = {}
        for market in config.markets:
            for rank in range(1, config.forward_ranks + 1):
                previous_price = float(
                    curves_by_key[(previous_date, market, rank)][
                        "forward_price_eur_mwh"
                    ]
                )
                current_price = float(
                    curves_by_key[(scenario_date, market, rank)][
                        "forward_price_eur_mwh"
                    ]
                )
                factor_returns[f"{market}:{rank}"] = (
                    current_price / previous_price - 1.0
                )
        if not _finite_number(fx_return) or any(
            not _finite_number(value) for value in factor_returns.values()
        ):
            raise ValueError("Historical scenario returns must be finite")
        scenarios.append(
            HistoricalScenario(
                scenario_index=index,
                previous_date=previous_date,
                scenario_date=scenario_date,
                fx_return=fx_return,
                factor_returns=factor_returns,
            )
        )
    return tuple(scenarios)


def _base_curve_maps(
    config: Stage5BConfig,
    inputs: PnlReplayInputs,
) -> tuple[
    dict[tuple[str, int], float],
    dict[tuple[str, str], int],
]:
    base_prices: dict[tuple[str, int], float] = {}
    rank_by_month: dict[tuple[str, str], int] = {}
    valuation_date = config.valuation_date.isoformat()
    for row in inputs.forward_curves:
        if row.get("valuation_date") != valuation_date:
            continue
        market = str(row["market_id"])
        rank = int(row["curve_rank"])
        base_prices[(market, rank)] = float(row["forward_price_eur_mwh"])
        rank_by_month[(market, str(row["delivery_month"]))] = rank
    return base_prices, rank_by_month


def _contract_results_for_scenario(
    run_id: str,
    scenario: HistoricalScenario,
    inputs: PnlReplayInputs,
    base_prices: Mapping[tuple[str, int], float],
    rank_by_month: Mapping[tuple[str, str], int],
    base_fx: float,
) -> tuple[ContractPnlResult, ...]:
    valuation_by_contract = {
        str(row["contract_id"]): row
        for row in inputs.valuation_contract_results
    }
    deliveries_by_contract: dict[str, list[Mapping[str, object]]] = defaultdict(list)
    for delivery in inputs.valuation_delivery_results:
        deliveries_by_contract[str(delivery["contract_id"])].append(delivery)

    scenario_fx = base_fx * (1.0 + scenario.fx_return)
    if not _finite_positive(scenario_fx):
        raise ValueError("Scenario EUR/CHF rate must be finite and positive")

    results: list[ContractPnlResult] = []
    for exposure in inputs.contract_exposures:
        contract_id = str(exposure["contract_id"])
        valuation = valuation_by_contract[contract_id]
        outcome = str(exposure["outcome_status"])
        if outcome not in ("VALUED", "EXCLUDED", "UNSUPPORTED", "BLOCKED"):
            raise ValueError(f"Unknown Stage 4.2 outcome {outcome!r}")
        if outcome != "VALUED":
            reason_value = valuation.get("reason") or exposure.get("blocking_reason")
            reason = (
                str(reason_value)
                if reason_value is not None and str(reason_value).strip()
                else f"Stage 4.2 outcome is {outcome}"
            )
            results.append(
                ContractPnlResult(
                    run_id=run_id,
                    scenario_index=scenario.scenario_index,
                    contract_id=contract_id,
                    outcome_status=outcome,
                    pnl_eur=None,
                    pnl_chf=None,
                    reason=reason,
                )
            )
            continue

        scenario_value_eur = 0.0
        for delivery in deliveries_by_contract.get(contract_id, []):
            market = str(delivery["market_id"])
            delivery_month = str(delivery["delivery_month"])
            rank = rank_by_month[(market, delivery_month)]
            factor_return = scenario.factor_returns[f"{market}:{rank}"]
            scenario_forward = base_prices[(market, rank)] * (1.0 + factor_return)
            sign = int(delivery["direction_sign"])
            scenario_value_eur += (
                sign
                * float(delivery["quantity_mwh"])
                * (scenario_forward - float(delivery["fixed_price_eur_mwh"]))
            )
        if not _finite_number(scenario_value_eur):
            raise ValueError(f"Scenario EUR value is not finite for {contract_id}")
        scenario_value_chf = scenario_value_eur * scenario_fx
        pnl_eur = scenario_value_eur - float(valuation["total_value_eur"])
        pnl_chf = scenario_value_chf - float(valuation["total_value_chf"])
        if not _finite_number(pnl_eur) or not _finite_number(pnl_chf):
            raise ValueError(f"Scenario P&L is not finite for {contract_id}")
        results.append(
            ContractPnlResult(
                run_id=run_id,
                scenario_index=scenario.scenario_index,
                contract_id=contract_id,
                outcome_status="VALUED",
                pnl_eur=pnl_eur,
                pnl_chf=pnl_chf,
                reason=None,
            )
        )
    return tuple(results)


def _aggregate_scenario(
    run_id: str,
    scenario_index: int,
    exposures: Sequence[Mapping[str, object]],
    results: Sequence[ContractPnlResult],
) -> tuple[PnlAggregation, ...]:
    result_by_contract = {result.contract_id: result for result in results}
    groups: dict[
        tuple[str, str],
        list[tuple[Mapping[str, object], ContractPnlResult]],
    ] = defaultdict(list)
    for exposure in exposures:
        contract_id = str(exposure["contract_id"])
        result = result_by_contract[contract_id]
        for level, (key_field, _) in _AGGREGATION_COLUMNS.items():
            groups[(level, str(exposure[key_field]))].append((exposure, result))

    aggregations: list[PnlAggregation] = []
    for (level, key), members in sorted(groups.items()):
        counts = Counter(result.outcome_status for _, result in members)
        pnl_eur = sum(
            result.pnl_eur or 0.0
            for _, result in members
            if result.outcome_status == "VALUED"
        )
        pnl_chf = sum(
            result.pnl_chf or 0.0
            for _, result in members
            if result.outcome_status == "VALUED"
        )
        commodities = {str(exposure["commodity"]) for exposure, _ in members}
        commodity = next(iter(commodities)) if len(commodities) == 1 else None
        aggregations.append(
            PnlAggregation(
                run_id=run_id,
                scenario_index=scenario_index,
                aggregation_level=level,
                aggregation_key=key,
                commodity=commodity,
                contract_count=len(members),
                valued_contract_count=counts["VALUED"],
                excluded_contract_count=counts["EXCLUDED"],
                unsupported_contract_count=counts["UNSUPPORTED"],
                blocked_contract_count=counts["BLOCKED"],
                pnl_eur=pnl_eur,
                pnl_chf=pnl_chf,
            )
        )
    return tuple(aggregations)


def _aggregation_reconciles(
    config: Stage5BConfig,
    scenarios: Sequence[HistoricalScenario],
    exposures: Sequence[Mapping[str, object]],
    results_by_scenario: Mapping[int, Sequence[ContractPnlResult]],
    aggregations_by_scenario: Mapping[int, Sequence[PnlAggregation]],
) -> tuple[bool, str]:
    expected_count = len(exposures)
    for scenario in scenarios:
        results = results_by_scenario[scenario.scenario_index]
        aggregations = aggregations_by_scenario[scenario.scenario_index]
        if len(results) != expected_count:
            return False, f"{scenario.scenario_index}: {len(results)} contract results"
        outcome_counts = Counter(result.outcome_status for result in results)
        if sum(outcome_counts.values()) != expected_count:
            return False, f"{scenario.scenario_index}: outcome counts do not sum"
        for level in config.aggregation_levels.values():
            groups = [
                aggregation
                for aggregation in aggregations
                if aggregation.aggregation_level == level
            ]
            if sum(item.contract_count for item in groups) != expected_count:
                return False, f"{scenario.scenario_index}: {level} counts do not reconcile"
            contract_eur = sum(
                result.pnl_eur or 0.0
                for result in results
                if result.outcome_status == "VALUED"
            )
            contract_chf = sum(
                result.pnl_chf or 0.0
                for result in results
                if result.outcome_status == "VALUED"
            )
            aggregate_eur = sum(item.pnl_eur for item in groups)
            aggregate_chf = sum(item.pnl_chf for item in groups)
            if not all(
                _finite_number(value)
                for value in (contract_eur, contract_chf, aggregate_eur, aggregate_chf)
            ):
                return False, f"{scenario.scenario_index}: {level} totals are not finite"
            if not math.isclose(
                aggregate_eur,
                contract_eur,
                rel_tol=0.0,
                abs_tol=config.reconciliation_tolerance,
            ):
                return False, f"{scenario.scenario_index}: {level} EUR P&L differs"
            if not math.isclose(
                aggregate_chf,
                contract_chf,
                rel_tol=0.0,
                abs_tol=config.reconciliation_tolerance,
            ):
                return False, f"{scenario.scenario_index}: {level} CHF P&L differs"
    return True, f"{len(scenarios)} scenarios reconcile at all dimensions"


def _control(
    run_id: str,
    name: str,
    dataset: str,
    status: ControlStatus,
    expected: str,
    observed: str,
    checked_at: str,
    reason: str | None = None,
) -> PnlControlRecord:
    return {
        "run_id": run_id,
        "control_name": name,
        "dataset_name": dataset,
        "severity": "BLOCKING",
        "expected_value": expected,
        "observed_value": observed,
        "status": status,
        "exception_message": reason,
        "checked_at": checked_at,
    }


def _insert_provenance(
    connection: sqlite3.Connection,
    records: Sequence[PnlInputProvenance],
) -> None:
    connection.executemany(
        """
        INSERT INTO pnl_run_inputs (
            run_id, dataset_name, start_date, end_date, source_version,
            seed_id, record_count, content_fingerprint
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                record["run_id"],
                record["dataset_name"],
                record["start_date"],
                record["end_date"],
                record["source_version"],
                record["seed_id"],
                record["record_count"],
                record["content_fingerprint"],
            )
            for record in records
        ],
    )


def _insert_controls(
    connection: sqlite3.Connection,
    controls: Sequence[PnlControlRecord],
) -> None:
    if {control["control_name"] for control in controls} != set(PNL_CONTROL_NAMES):
        raise ValueError("Stage 5B must record each approved control exactly once")
    connection.executemany(
        """
        INSERT INTO pnl_control_results (
            run_id, control_name, dataset_name, severity, expected_value,
            observed_value, status, exception_message, checked_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                control["run_id"],
                control["control_name"],
                control["dataset_name"],
                control["severity"],
                control["expected_value"],
                control["observed_value"],
                control["status"],
                control["exception_message"],
                control["checked_at"],
            )
            for control in controls
        ],
    )


def _insert_summary(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    config: Stage5BConfig,
    coverage_status: str,
    completed_at: str,
    counts: Mapping[str, int],
    scenario_count: int,
    contract_result_count: int,
    aggregation_count: int,
    blocking_control_count: int,
    reconciled: bool,
) -> None:
    connection.execute(
        """
        INSERT INTO pnl_run_summary (
            run_id, coverage_status, policy_version, completed_at,
            historical_start_date, historical_end_date,
            selected_contract_count, valued_contract_count,
            excluded_contract_count, unsupported_contract_count,
            blocked_contract_count, scenario_count, contract_result_count,
            aggregation_count, control_count, blocking_control_count,
            reconciliation_tolerance, is_reconciled
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            coverage_status,
            config.configuration_version,
            completed_at,
            config.historical_start_date.isoformat(),
            config.historical_end_date.isoformat(),
            counts["selected"],
            counts["valued"],
            counts["excluded"],
            counts["unsupported"],
            counts["blocked"],
            scenario_count,
            contract_result_count,
            aggregation_count,
            len(PNL_CONTROL_NAMES),
            blocking_control_count,
            config.reconciliation_tolerance,
            int(reconciled),
        ),
    )


def _outcome_counts(inputs: PnlReplayInputs) -> dict[str, int]:
    rows = inputs.valuation_contract_results or inputs.contract_exposures
    counts = Counter(str(row.get("outcome_status")) for row in rows)
    return {
        "selected": len(rows),
        "valued": counts["VALUED"],
        "excluded": counts["EXCLUDED"],
        "unsupported": counts["UNSUPPORTED"],
        "blocked": counts["BLOCKED"],
    }


def _persist_failed_preflight(
    connection: sqlite3.Connection,
    run_id: str,
    config: Stage5BConfig,
    inputs: PnlReplayInputs,
    timestamp: str,
) -> PnlReplaySummary:
    controls = list(inputs.controls)
    controls.append(
        _control(
            run_id,
            "pnl_aggregation_reconciliation",
            "P&L_RESULTS",
            "WARN",
            "reconciliation after successful preflight",
            "not run because a preflight control failed",
            timestamp,
            "P&L aggregation was not run after failed preflight",
        )
    )
    _insert_provenance(connection, _input_provenance(run_id, config, inputs))
    _insert_controls(connection, controls)
    counts = _outcome_counts(inputs)
    blocking_count = sum(control["status"] == "FAIL" for control in controls)
    _insert_summary(
        connection,
        run_id=run_id,
        config=config,
        coverage_status="FAILED",
        completed_at=timestamp,
        counts=counts,
        scenario_count=0,
        contract_result_count=0,
        aggregation_count=0,
        blocking_control_count=blocking_count,
        reconciled=False,
    )
    return PnlReplaySummary(
        run_id=run_id,
        coverage_status="FAILED",
        selected_contract_count=counts["selected"],
        valued_contract_count=counts["valued"],
        excluded_contract_count=counts["excluded"],
        unsupported_contract_count=counts["unsupported"],
        blocked_contract_count=counts["blocked"],
        scenario_count=0,
    )


def _insert_scenario_outputs(
    connection: sqlite3.Connection,
    run_id: str,
    scenario: HistoricalScenario,
    results: Sequence[ContractPnlResult],
    aggregations: Sequence[PnlAggregation],
) -> None:
    connection.execute(
        """
        INSERT INTO pnl_scenarios (
            run_id, scenario_index, previous_date, scenario_date, fx_return,
            factor_returns_json, factor_return_count, contract_result_count,
            aggregation_count, is_reconciled
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            scenario.scenario_index,
            scenario.previous_date,
            scenario.scenario_date,
            scenario.fx_return,
            json.dumps(
                scenario.factor_returns,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ),
            len(scenario.factor_returns),
            len(results),
            len(aggregations),
            1,
        ),
    )
    connection.executemany(
        """
        INSERT INTO contract_pnl_results (
            run_id, scenario_index, contract_id, outcome_status,
            pnl_eur, pnl_chf, reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                result.run_id,
                result.scenario_index,
                result.contract_id,
                result.outcome_status,
                result.pnl_eur,
                result.pnl_chf,
                result.reason,
            )
            for result in results
        ],
    )
    connection.executemany(
        """
        INSERT INTO pnl_aggregations (
            run_id, scenario_index, aggregation_level, aggregation_key,
            commodity, contract_count, valued_contract_count,
            excluded_contract_count, unsupported_contract_count,
            blocked_contract_count, pnl_eur, pnl_chf
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                aggregation.run_id,
                aggregation.scenario_index,
                aggregation.aggregation_level,
                aggregation.aggregation_key,
                aggregation.commodity,
                aggregation.contract_count,
                aggregation.valued_contract_count,
                aggregation.excluded_contract_count,
                aggregation.unsupported_contract_count,
                aggregation.blocked_contract_count,
                aggregation.pnl_eur,
                aggregation.pnl_chf,
            )
            for aggregation in aggregations
        ],
    )


def run_pnl_replay(
    connection: sqlite3.Connection,
    run_id: str,
    config: Stage5BConfig,
    completed_at: datetime | None = None,
) -> PnlReplaySummary:
    """Replay historical one-day changes against the Stage 4.2 base valuation."""
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id must be a non-empty string")
    if (
        config.stage != "5B"
        or config.configuration_version != "stage5b-1.0"
        or config.scenario_method != "HISTORICAL_TENOR_SIMPLE_RETURN"
        or config.curve_mapping != "CURVE_RANK"
        or config.fx_method != "PAIRED_SIMPLE_RETURN"
        or config.valuation_method != "UNDISCOUNTED_FORWARD_MARK"
        or config.discounting != "NONE"
        or config.rounding != "PRESENTATION_ONLY"
    ):
        raise ValueError("Unsupported or inconsistent Stage 5B replay policy")

    timestamp = completed_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    timestamp_text = timestamp.isoformat()
    connection.execute("SAVEPOINT stage5b_pnl_replay")
    try:
        existing = connection.execute(
            """
            SELECT EXISTS (
                SELECT 1 FROM pnl_run_summary WHERE run_id = ?
            ) OR EXISTS (
                SELECT 1 FROM pnl_scenarios WHERE run_id = ?
            )
            """,
            (run_id, run_id),
        ).fetchone()
        if existing is not None and existing[0]:
            raise ValueError(f"P&L replay outputs already exist for run_id {run_id}")

        inputs = collect_pnl_preflight(
            connection,
            run_id,
            config,
            completed_at,
        )
        preflight_passed = all(
            control["status"] == "PASS" for control in inputs.controls
        )
        if not preflight_passed:
            summary = _persist_failed_preflight(
                connection,
                run_id,
                config,
                inputs,
                timestamp_text,
            )
            connection.execute("RELEASE SAVEPOINT stage5b_pnl_replay")
            return summary

        scenarios = _make_scenarios(config, inputs)
        base_prices, rank_by_month = _base_curve_maps(config, inputs)
        fx_by_date = {str(row["fx_date"]): row for row in inputs.fx_rates}
        base_fx = float(fx_by_date[config.valuation_date.isoformat()]["rate_chf_per_eur"])

        results_by_scenario: dict[int, tuple[ContractPnlResult, ...]] = {}
        aggregations_by_scenario: dict[int, tuple[PnlAggregation, ...]] = {}
        all_results: list[ContractPnlResult] = []
        all_aggregations: list[PnlAggregation] = []
        for scenario in scenarios:
            results = _contract_results_for_scenario(
                run_id,
                scenario,
                inputs,
                base_prices,
                rank_by_month,
                base_fx,
            )
            aggregations = _aggregate_scenario(
                run_id,
                scenario.scenario_index,
                inputs.contract_exposures,
                results,
            )
            results_by_scenario[scenario.scenario_index] = results
            aggregations_by_scenario[scenario.scenario_index] = aggregations
            all_results.extend(results)
            all_aggregations.extend(aggregations)

        reconciled, observed_reconciliation = _aggregation_reconciles(
            config,
            scenarios,
            inputs.contract_exposures,
            results_by_scenario,
            aggregations_by_scenario,
        )
        final_control = _control(
            run_id,
            "pnl_aggregation_reconciliation",
            "P&L_RESULTS",
            "PASS" if reconciled else "FAIL",
            "contract and aggregation totals reconcile at every scenario and dimension",
            observed_reconciliation,
            timestamp_text,
            None if reconciled else "P&L results do not reconcile",
        )
        controls = [*inputs.controls, final_control]
        blocking_count = sum(control["status"] == "FAIL" for control in controls)
        stage_counts = _outcome_counts(inputs)
        coverage_status: CoverageStatus = (
            "FAILED"
            if blocking_count
            else "PARTIAL"
            if stage_counts["unsupported"] > 0
            else "FULL"
        )

        _insert_provenance(connection, _input_provenance(run_id, config, inputs))
        for scenario in scenarios:
            _insert_scenario_outputs(
                connection,
                run_id,
                scenario,
                results_by_scenario[scenario.scenario_index],
                aggregations_by_scenario[scenario.scenario_index],
            )
        _insert_controls(connection, controls)
        _insert_summary(
            connection,
            run_id=run_id,
            config=config,
            coverage_status=coverage_status,
            completed_at=timestamp_text,
            counts=stage_counts,
            scenario_count=len(scenarios),
            contract_result_count=len(all_results),
            aggregation_count=len(all_aggregations),
            blocking_control_count=blocking_count,
            reconciled=reconciled and blocking_count == 0,
        )

        reconciliation_row = connection.execute(
            """
            SELECT is_reconciled
            FROM pnl_run_reconciliation
            WHERE run_id = ?
            """,
            (run_id,),
        ).fetchone()
        persisted_reconciled = (
            reconciliation_row is not None and reconciliation_row[0] == 1
        )
        if not persisted_reconciled and coverage_status != "FAILED":
            connection.execute(
                """
                UPDATE pnl_control_results
                SET status = 'FAIL',
                    exception_message = 'Persisted SQL reconciliation failed'
                WHERE run_id = ?
                    AND control_name = 'pnl_aggregation_reconciliation'
                """,
                (run_id,),
            )
            connection.execute(
                """
                UPDATE pnl_run_summary
                SET coverage_status = 'FAILED',
                    blocking_control_count = 1,
                    is_reconciled = 0
                WHERE run_id = ?
                """,
                (run_id,),
            )
            coverage_status = "FAILED"

        connection.execute("RELEASE SAVEPOINT stage5b_pnl_replay")
        return PnlReplaySummary(
            run_id=run_id,
            coverage_status=coverage_status,
            selected_contract_count=stage_counts["selected"],
            valued_contract_count=stage_counts["valued"],
            excluded_contract_count=stage_counts["excluded"],
            unsupported_contract_count=stage_counts["unsupported"],
            blocked_contract_count=stage_counts["blocked"],
            scenario_count=len(scenarios),
        )
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT stage5b_pnl_replay")
        connection.execute("RELEASE SAVEPOINT stage5b_pnl_replay")
        raise
