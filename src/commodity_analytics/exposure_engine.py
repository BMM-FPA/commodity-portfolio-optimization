"""Stage 5A contract exposure generation and persistence."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timezone
import sqlite3
from typing import Mapping, Sequence

from commodity_analytics.exposure_controls import (
    EXPOSURE_CONTROL_NAMES,
    aggregate_exposures,
    aggregation_reconciles,
    close,
    finite_number,
    make_control,
)
from commodity_analytics.exposure_models import (
    ContractExposure,
    CoverageStatus,
    ExposureAggregation,
    ExposureControlRecord,
    ExposureOutcomeStatus,
    ExposureRunSummary,
)
from commodity_analytics.stage5_config import Stage5AConfig


_OUTCOME_STATUSES = {"VALUED", "EXCLUDED", "UNSUPPORTED", "BLOCKED"}
_TOLERANCE = 1e-9


class _ExposureInputError(ValueError):
    def __init__(self, control: str, message: str) -> None:
        super().__init__(message)
        self.control = control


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


def _month_range(start_month: object, end_month: object) -> tuple[str, ...]:
    try:
        start = date.fromisoformat(str(start_month))
        end = date.fromisoformat(str(end_month))
    except ValueError:
        return ()
    if start.day != 1 or end.day != 1 or end < start:
        return ()

    months: list[str] = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        months.append(f"{year:04d}-{month:02d}-01")
        if month == 12:
            year, month = year + 1, 1
        else:
            month += 1
    return tuple(months)


def _signed_schedule_quantity(
    contract: Mapping[str, object],
    periods: Sequence[Mapping[str, object]],
    valuation_date: date,
) -> tuple[float, float, tuple[str, ...]]:
    if contract["contract_status"] != "OPEN":
        return 0.0, 0.0, ()
    if contract["delivery_status"] not in ("PRE_DELIVERY", "IN_DELIVERY"):
        raise _ExposureInputError(
            "delivery_schedule_integrity",
            f"Open contract {contract['contract_id']} has an invalid delivery status",
        )

    expected_months = _month_range(
        contract["delivery_start_month"],
        contract["delivery_end_month"],
    )
    observed_months = tuple(str(period["delivery_month"]) for period in periods)
    if not expected_months or observed_months != expected_months:
        raise _ExposureInputError(
            "delivery_schedule_integrity",
            f"Contract {contract['contract_id']} delivery months are incomplete or invalid",
        )

    buy_quantity = 0.0
    sell_quantity = 0.0
    planned_months: list[str] = []
    for period in periods:
        month = date.fromisoformat(str(period["delivery_month"]))
        quantity = period["quantity_mwh"]
        if (
            not finite_number(quantity)
            or float(quantity) <= 0
            or period["period_status"] not in ("PLANNED", "DELIVERED", "CANCELLED")
        ):
            raise _ExposureInputError(
                "delivery_schedule_integrity",
                f"Contract {contract['contract_id']} has an invalid delivery period",
            )
        if period["period_status"] == "PLANNED":
            if month <= valuation_date:
                raise _ExposureInputError(
                    "delivery_schedule_integrity",
                    f"Contract {contract['contract_id']} has a past planned delivery",
                )
            planned_months.append(str(period["delivery_month"]))
            if contract["direction"] == "BUY":
                buy_quantity += float(quantity)
            elif contract["direction"] == "SELL":
                sell_quantity += float(quantity)
        elif (
            period["period_status"] == "DELIVERED"
            and month > valuation_date
        ):
            raise _ExposureInputError(
                "delivery_schedule_integrity",
                f"Contract {contract['contract_id']} has a future delivered period",
            )

    return buy_quantity, sell_quantity, tuple(planned_months)


def _contract_exposure(
    run_id: str,
    config: Stage5AConfig,
    contract: Mapping[str, object],
    result: Mapping[str, object],
    periods: Sequence[Mapping[str, object]],
    components: Sequence[Mapping[str, object]],
) -> ContractExposure:
    contract_id = str(contract["contract_id"])
    status = result["outcome_status"]
    if status not in _OUTCOME_STATUSES:
        raise _ExposureInputError(
            "valuation_outcome_consistency",
            f"Contract {contract_id} has unknown outcome {status!r}",
        )
    if status == "VALUED":
        outcome_status: ExposureOutcomeStatus = "VALUED"
    elif status == "EXCLUDED":
        outcome_status = "EXCLUDED"
    elif status == "UNSUPPORTED":
        outcome_status = "UNSUPPORTED"
    else:
        outcome_status = "BLOCKED"

    if (
        contract["portfolio_id"] != config.portfolio_id
        or contract["quantity_unit"] != config.energy_unit
        or contract["price_currency"] != config.commodity_price_currency
        or contract["price_unit"] != config.commodity_price_unit
        or contract["reporting_currency"] != config.reporting_currency
        or contract["market_price_currency"] != config.commodity_price_currency
        or contract["market_price_unit"] != config.commodity_price_unit
        or contract["direction"] not in ("BUY", "SELL")
        or contract["commodity"] not in ("POWER", "GAS")
    ):
        raise _ExposureInputError(
            "unit_direction_validity",
            f"Contract {contract_id} has mismatched units, dimensions, or direction",
        )

    buy_quantity, sell_quantity, planned_months = _signed_schedule_quantity(
        contract,
        periods,
        config.valuation_date,
    )
    value_eur: float | None = None
    value_chf: float | None = None
    reason = result["reason"]

    if status == "VALUED":
        component_months = tuple(
            str(component["delivery_month"]) for component in components
        )
        if not components or component_months != planned_months:
            raise _ExposureInputError(
                "valued_delivery_quantity_reconciliation",
                f"Valued contract {contract_id} delivery results do not match its planned schedule",
            )
        component_buy = 0.0
        component_sell = 0.0
        component_value_eur = 0.0
        component_value_chf = 0.0
        for component in components:
            quantity = component["quantity_mwh"]
            direction_sign = component["direction_sign"]
            amount_eur = component["value_eur"]
            amount_chf = component["value_chf"]
            fx_rate = component["fx_rate_chf_per_eur"]
            if (
                not finite_number(quantity)
                or float(quantity) <= 0
                or direction_sign not in (-1, 1)
                or not finite_number(amount_eur)
                or not finite_number(amount_chf)
                or not finite_number(fx_rate)
                or float(fx_rate) <= 0
                or component["valuation_date"] != config.valuation_date.isoformat()
                or component["fx_date"] != config.valuation_date.isoformat()
                or component["market_id"] != contract["market_id"]
                or not close(
                    float(amount_chf),
                    float(amount_eur) * float(fx_rate),
                    _TOLERANCE,
                )
            ):
                raise _ExposureInputError(
                    "valuation_amount_fx_reconciliation",
                    f"Valued contract {contract_id} has invalid delivery values or FX",
                )
            if direction_sign == 1:
                component_buy += float(quantity)
            else:
                component_sell += float(quantity)
            component_value_eur += float(amount_eur)
            component_value_chf += float(amount_chf)

        if (
            not close(component_buy, buy_quantity, _TOLERANCE)
            or not close(component_sell, sell_quantity, _TOLERANCE)
        ):
            raise _ExposureInputError(
                "valued_delivery_quantity_reconciliation",
                f"Valued contract {contract_id} quantities do not reconcile",
            )
        if (
            not finite_number(result["total_value_eur"])
            or not finite_number(result["total_value_chf"])
            or not close(
                result["total_value_eur"],
                component_value_eur,
                _TOLERANCE,
            )
            or not close(
                result["total_value_chf"],
                component_value_chf,
                _TOLERANCE,
            )
        ):
            raise _ExposureInputError(
                "valuation_amount_fx_reconciliation",
                f"Valued contract {contract_id} totals do not reconcile to delivery values",
            )
        value_eur = float(result["total_value_eur"])
        value_chf = float(result["total_value_chf"])
        reason = None
    elif components:
        raise _ExposureInputError(
            "valuation_outcome_consistency",
            f"Non-valued contract {contract_id} has delivery valuation results",
        )

    gross_positive_mwh = buy_quantity
    gross_negative_mwh = -sell_quantity
    net_mwh = gross_positive_mwh + gross_negative_mwh
    absolute_gross_mwh = buy_quantity + sell_quantity
    if not all(
        finite_number(value)
        for value in (
            buy_quantity,
            sell_quantity,
            gross_positive_mwh,
            gross_negative_mwh,
            net_mwh,
            absolute_gross_mwh,
        )
    ):
        raise _ExposureInputError(
            "numeric_finiteness",
            f"Contract {contract_id} produced a non-finite exposure",
        )

    return ContractExposure(
        run_id=run_id,
        contract_id=contract_id,
        portfolio_id=str(contract["portfolio_id"]),
        book_id=str(contract["book_id"]),
        commodity=str(contract["commodity"]),
        market_id=str(contract["market_id"]),
        contract_type=str(contract["contract_type"]),
        contract_status=str(contract["contract_status"]),
        delivery_status=str(contract["delivery_status"]),
        direction=str(contract["direction"]),
        maturity_bucket=str(contract["maturity_bucket"]),
        valuation_inclusion_flag=int(contract["valuation_inclusion_flag"]),
        outcome_status=outcome_status,
        buy_quantity_mwh=buy_quantity,
        sell_quantity_mwh=sell_quantity,
        gross_positive_mwh=gross_positive_mwh,
        gross_negative_mwh=gross_negative_mwh,
        net_mwh=net_mwh,
        absolute_gross_mwh=absolute_gross_mwh,
        gross_positive_value_eur=max(value_eur, 0.0) if value_eur is not None else None,
        gross_negative_value_eur=min(value_eur, 0.0) if value_eur is not None else None,
        net_value_eur=value_eur,
        net_value_chf=value_chf,
        blocking_reason=str(reason) if status != "VALUED" and reason else None,
    )


def _load_run(
    connection: sqlite3.Connection,
    run_id: str,
) -> dict[str, object] | None:
    rows = _fetchall(
        connection,
        """
        SELECT
            valuation_runs.run_id,
            valuation_runs.portfolio_id,
            valuation_runs.valuation_date,
            valuation_runs.reporting_currency,
            valuation_runs.configuration_version,
            valuation_run_summary.policy_version AS valuation_policy_version,
            run_manifest.stage AS manifest_stage,
            run_manifest.configuration_version AS manifest_configuration_version,
            run_manifest.run_status,
            valuation_run_summary.coverage_status AS valuation_coverage_status,
            valuation_run_summary.selected_contract_count,
            valuation_run_summary.valued_contract_count,
            valuation_run_summary.excluded_contract_count,
            valuation_run_summary.unsupported_contract_count,
            valuation_run_summary.blocked_contract_count,
            valuation_run_reconciliation.is_reconciled AS valuation_is_reconciled
        FROM valuation_runs
        JOIN run_manifest USING (run_id)
        LEFT JOIN valuation_run_summary USING (run_id)
        LEFT JOIN valuation_run_reconciliation USING (run_id)
        WHERE valuation_runs.run_id = ?
        """,
        (run_id,),
    )
    return rows[0] if len(rows) == 1 else None


def _load_contracts(
    connection: sqlite3.Connection,
    portfolio_id: str,
) -> tuple[dict[str, object], ...]:
    return _fetchall(
        connection,
        """
        SELECT
            contracts.*,
            markets.commodity,
            markets.price_currency AS market_price_currency,
            markets.price_unit AS market_price_unit
        FROM contracts
        JOIN markets ON markets.market_id = contracts.market_id
        WHERE contracts.portfolio_id = ?
        ORDER BY contracts.contract_id
        """,
        (portfolio_id,),
    )


def _insert_controls(
    connection: sqlite3.Connection,
    controls: Sequence[ExposureControlRecord],
) -> None:
    connection.executemany(
        """
        INSERT INTO exposure_control_results (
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


def _insert_exposures(
    connection: sqlite3.Connection,
    exposures: Sequence[ContractExposure],
) -> None:
    connection.executemany(
        """
        INSERT INTO contract_exposures (
            run_id, contract_id, portfolio_id, book_id, commodity, market_id,
            contract_type, contract_status, delivery_status, direction,
            maturity_bucket, outcome_status, valuation_inclusion_flag,
            buy_quantity_mwh, sell_quantity_mwh, gross_positive_mwh,
            gross_negative_mwh, net_mwh, absolute_gross_mwh,
            gross_positive_value_eur, gross_negative_value_eur, net_value_eur,
            net_value_chf, blocking_reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row.run_id,
                row.contract_id,
                row.portfolio_id,
                row.book_id,
                row.commodity,
                row.market_id,
                row.contract_type,
                row.contract_status,
                row.delivery_status,
                row.direction,
                row.maturity_bucket,
                row.outcome_status,
                row.valuation_inclusion_flag,
                row.buy_quantity_mwh,
                row.sell_quantity_mwh,
                row.gross_positive_mwh,
                row.gross_negative_mwh,
                row.net_mwh,
                row.absolute_gross_mwh,
                row.gross_positive_value_eur,
                row.gross_negative_value_eur,
                row.net_value_eur,
                row.net_value_chf,
                row.blocking_reason,
            )
            for row in exposures
        ],
    )


def _insert_aggregations(
    connection: sqlite3.Connection,
    aggregations: Sequence[ExposureAggregation],
) -> None:
    connection.executemany(
        """
        INSERT INTO exposure_aggregations (
            run_id, aggregation_level, aggregation_key, commodity,
            contract_count, valued_contract_count, excluded_contract_count,
            unsupported_contract_count, blocked_contract_count,
            buy_quantity_mwh, sell_quantity_mwh, gross_positive_mwh,
            gross_negative_mwh, net_mwh, absolute_gross_mwh,
            gross_positive_value_eur, gross_negative_value_eur,
            net_value_eur, net_value_chf
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row.run_id,
                row.aggregation_level,
                row.aggregation_key,
                row.commodity,
                row.contract_count,
                row.valued_contract_count,
                row.excluded_contract_count,
                row.unsupported_contract_count,
                row.blocked_contract_count,
                row.buy_quantity_mwh,
                row.sell_quantity_mwh,
                row.gross_positive_mwh,
                row.gross_negative_mwh,
                row.net_mwh,
                row.absolute_gross_mwh,
                row.gross_positive_value_eur,
                row.gross_negative_value_eur,
                row.net_value_eur,
                row.net_value_chf,
            )
            for row in aggregations
        ],
    )


def _insert_summary(
    connection: sqlite3.Connection,
    summary: ExposureRunSummary,
    completed_at: str,
) -> None:
    connection.execute(
        """
        INSERT INTO exposure_run_summary (
            run_id, coverage_status, policy_version, completed_at,
            selected_contract_count, valued_contract_count,
            excluded_contract_count, unsupported_contract_count,
            blocked_contract_count, contract_exposure_count,
            aggregation_count, net_mwh, net_value_eur, net_value_chf,
            blocking_control_count, is_reconciled
        ) VALUES (?, ?, 'stage5a-1.0', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            summary.run_id,
            summary.coverage_status,
            completed_at,
            summary.selected_contract_count,
            summary.valued_contract_count,
            summary.excluded_contract_count,
            summary.unsupported_contract_count,
            summary.blocked_contract_count,
            summary.contract_exposure_count,
            summary.aggregation_count,
            summary.net_mwh,
            summary.net_value_eur,
            summary.net_value_chf,
            summary.blocking_control_count,
            int(summary.is_reconciled),
        ),
    )


def run_exposure(
    connection: sqlite3.Connection,
    run_id: str,
    config: Stage5AConfig,
    completed_at: datetime | None = None,
) -> ExposureRunSummary:
    """Generate Stage 5A exposures from a reconciled Stage 4.2 valuation run."""
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id must be a non-empty string")
    if config.stage != "5A" or config.configuration_version != "stage5a-1.0":
        raise ValueError("Unsupported or inconsistent Stage 5A exposure policy")

    timestamp = completed_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    timestamp_text = timestamp.isoformat()

    existing = connection.execute(
        """
        SELECT
            EXISTS (SELECT 1 FROM exposure_run_summary WHERE run_id = ?)
            OR EXISTS (SELECT 1 FROM contract_exposures WHERE run_id = ?)
            OR EXISTS (SELECT 1 FROM exposure_aggregations WHERE run_id = ?)
            OR EXISTS (SELECT 1 FROM exposure_control_results WHERE run_id = ?)
        """,
        (run_id, run_id, run_id, run_id),
    ).fetchone()
    if existing is not None and existing[0]:
        raise ValueError(f"Exposure outputs already exist for run_id {run_id}")

    valuation_run = _load_run(connection, run_id)
    if valuation_run is None:
        raise ValueError(f"No Stage 4.2 valuation run exists for run_id {run_id}")

    contracts = _load_contracts(connection, config.portfolio_id)
    results = _fetchall(
        connection,
        """
        SELECT *
        FROM valuation_contract_results
        WHERE run_id = ?
        ORDER BY contract_id
        """,
        (run_id,),
    )
    delivery_results = _fetchall(
        connection,
        """
        SELECT *
        FROM valuation_delivery_results
        WHERE run_id = ?
        ORDER BY contract_id, delivery_month
        """,
        (run_id,),
    )
    periods = _fetchall(
        connection,
        """
        SELECT contract_delivery_periods.*
        FROM contract_delivery_periods
        JOIN contracts USING (contract_id)
        WHERE contracts.portfolio_id = ?
        ORDER BY contract_delivery_periods.contract_id,
                 contract_delivery_periods.delivery_month
        """,
        (config.portfolio_id,),
    )
    results_by_contract = {
        str(row["contract_id"]): row for row in results
    }
    periods_by_contract: dict[str, list[dict[str, object]]] = defaultdict(list)
    deliveries_by_contract: dict[str, list[dict[str, object]]] = defaultdict(list)
    for period in periods:
        periods_by_contract[str(period["contract_id"])].append(period)
    for delivery in delivery_results:
        deliveries_by_contract[str(delivery["contract_id"])].append(delivery)

    contract_ids = [str(row["contract_id"]) for row in contracts]
    result_ids = [str(row["contract_id"]) for row in results]
    counts = Counter(str(row["outcome_status"]) for row in results)
    controls_ok: dict[str, bool] = {name: True for name in EXPOSURE_CONTROL_NAMES}
    issues: dict[str, list[str]] = defaultdict(list)

    def fail(control_name: str, message: str) -> None:
        controls_ok[control_name] = False
        issues[control_name].append(message)

    source_is_terminal_and_reconciled = (
        valuation_run.get("manifest_stage") == "4.2"
        and valuation_run.get("manifest_configuration_version") == "stage4-2.0"
        and valuation_run.get("configuration_version") == "stage4-2.0"
        and valuation_run.get("valuation_policy_version") == "stage4-2.0"
        and valuation_run.get("run_status") in ("SUCCESS", "FAILED")
        and valuation_run.get("valuation_coverage_status")
        in ("FULL", "PARTIAL", "FAILED")
        and valuation_run.get("valuation_is_reconciled") == 1
    )
    if not source_is_terminal_and_reconciled:
        fail(
            "valuation_run_eligibility",
            "Stage 4.2 run must be terminal and reconciled",
        )

    config_matches = (
        valuation_run.get("portfolio_id") == config.portfolio_id
        and valuation_run.get("valuation_date") == config.valuation_date.isoformat()
        and valuation_run.get("reporting_currency") == config.reporting_currency
    )
    if not config_matches:
        fail(
            "stage_configuration_alignment",
            "Stage 4.2 run identity and policy must match Stage 5A",
        )

    population_matches = (
        bool(contracts)
        and len(contract_ids) == len(set(contract_ids))
        and len(result_ids) == len(set(result_ids))
        and set(contract_ids) == set(result_ids)
        and valuation_run.get("selected_contract_count") == len(contracts)
    )
    if not population_matches:
        fail(
            "contract_population_completeness",
            "Stage 4.2 results must cover the selected portfolio exactly once",
        )

    valid_statuses = all(status in _OUTCOME_STATUSES for status in counts)
    status_counts_match = all(
        valuation_run.get(f"{status.lower()}_contract_count") == counts[status]
        for status in _OUTCOME_STATUSES
    )
    lifecycle_matches = (
        (valuation_run.get("run_status") == "SUCCESS" and counts["BLOCKED"] == 0)
        or (valuation_run.get("run_status") == "FAILED" and counts["BLOCKED"] > 0)
    )
    if not valid_statuses or not status_counts_match or not lifecycle_matches:
        fail(
            "valuation_outcome_consistency",
            "Stage 4.2 outcome counts or lifecycle are inconsistent",
        )
    elif counts["BLOCKED"] > 0:
        fail(
            "valuation_outcome_consistency",
            f"{counts['BLOCKED']} source contract outcome(s) are BLOCKED",
        )

    exposures: list[ContractExposure] = []
    for contract in contracts:
        contract_id = str(contract["contract_id"])
        result = results_by_contract.get(contract_id)
        if result is None:
            continue
        if not all(
            isinstance(contract.get(field), str) and str(contract[field]).strip()
            for field in (
                "portfolio_id",
                "book_id",
                "commodity",
                "market_id",
                "contract_type",
                "contract_status",
                "delivery_status",
                "direction",
                "maturity_bucket",
            )
        ):
            fail(
                "contract_metadata_consistency",
                f"Contract {contract_id} has missing exposure dimensions",
            )
        try:
            exposure = _contract_exposure(
                run_id,
                config,
                contract,
                result,
                periods_by_contract.get(contract_id, ()),
                deliveries_by_contract.get(contract_id, ()),
            )
        except _ExposureInputError as error:
            fail(error.control, str(error))
            continue
        exposures.append(exposure)

    if len(exposures) != len(contracts):
        fail(
            "contract_population_completeness",
            f"Generated {len(exposures)} exposures for {len(contracts)} contracts",
        )

    aggregations = aggregate_exposures(exposures)
    if not aggregation_reconciles(exposures, aggregations, _TOLERANCE):
        fail(
            "dimension_aggregation_reconciliation",
            "One or more dimension aggregates do not reconcile to contract records",
        )

    outcome_counts = Counter(row.outcome_status for row in exposures)
    coverage_status: CoverageStatus = (
        "FAILED"
        if outcome_counts["BLOCKED"] or not all(controls_ok.values())
        else "PARTIAL"
        if outcome_counts["UNSUPPORTED"]
        else "FULL"
    )
    valued = [row for row in exposures if row.outcome_status == "VALUED"]
    net_mwh = sum(row.net_mwh for row in exposures)
    net_value_eur = (
        sum(float(row.net_value_eur) for row in valued) if valued else None
    )
    net_value_chf = (
        sum(float(row.net_value_chf) for row in valued) if valued else None
    )
    portfolio_aggregate = next(
        (
            row
            for row in aggregations
            if row.aggregation_level == "PORTFOLIO"
            and row.aggregation_key == config.portfolio_id
        ),
        None,
    )
    summary_reconciles = (
        portfolio_aggregate is not None
        and close(net_mwh, portfolio_aggregate.net_mwh, _TOLERANCE)
        and (
            (net_value_eur is None and portfolio_aggregate.net_value_eur is None)
            or close(
                net_value_eur,
                portfolio_aggregate.net_value_eur,
                _TOLERANCE,
            )
        )
        and (
            (net_value_chf is None and portfolio_aggregate.net_value_chf is None)
            or close(
                net_value_chf,
                portfolio_aggregate.net_value_chf,
                _TOLERANCE,
            )
        )
        and sum(outcome_counts.values()) == len(exposures)
    )
    if not summary_reconciles:
        fail(
            "run_summary_reconciliation",
            "Run summary totals do not reconcile to the portfolio aggregation",
        )

    if not all(
        finite_number(value)
        for value in (
            net_mwh,
            *(row.net_value_eur for row in valued),
            *(row.net_value_chf for row in valued),
        )
    ):
        fail("numeric_finiteness", "Run totals contain a non-finite value")

    coverage_status = (
        "FAILED"
        if outcome_counts["BLOCKED"] or not all(controls_ok.values())
        else "PARTIAL"
        if outcome_counts["UNSUPPORTED"]
        else "FULL"
    )
    controls = tuple(
        make_control(
            run_id,
            name,
            "VALUATION_RUN" if name in (
                "valuation_run_eligibility",
                "stage_configuration_alignment",
            ) else "CONTRACT_EXPOSURES",
            controls_ok[name],
            "PASS",
            "; ".join(issues[name]) if issues[name] else "validated",
            timestamp_text,
            issues[name][0] if issues[name] else f"{name} failed",
        )
        for name in EXPOSURE_CONTROL_NAMES
    )
    blocked_control_count = sum(
        control["severity"] == "BLOCKING" and control["status"] == "FAIL"
        for control in controls
    )
    reconciled = coverage_status != "FAILED" and blocked_control_count == 0
    summary = ExposureRunSummary(
        run_id=run_id,
        coverage_status=coverage_status,
        selected_contract_count=len(contracts),
        valued_contract_count=outcome_counts["VALUED"],
        excluded_contract_count=outcome_counts["EXCLUDED"],
        unsupported_contract_count=outcome_counts["UNSUPPORTED"],
        blocked_contract_count=outcome_counts["BLOCKED"],
        contract_exposure_count=len(exposures),
        aggregation_count=len(aggregations),
        net_mwh=net_mwh,
        net_value_eur=net_value_eur,
        net_value_chf=net_value_chf,
        blocking_control_count=blocked_control_count,
        is_reconciled=reconciled,
    )

    unexpected_failures = [
        name
        for name in EXPOSURE_CONTROL_NAMES
        if not controls_ok[name]
        and not (
            name == "valuation_outcome_consistency"
            and counts["BLOCKED"] > 0
            and valid_statuses
            and status_counts_match
            and valuation_run.get("run_status") == "FAILED"
        )
    ]
    if unexpected_failures:
        connection.execute("SAVEPOINT stage5a1_exposure_controls")
        try:
            _insert_controls(connection, controls)
            connection.execute("RELEASE SAVEPOINT stage5a1_exposure_controls")
        except Exception:
            connection.execute("ROLLBACK TO SAVEPOINT stage5a1_exposure_controls")
            connection.execute("RELEASE SAVEPOINT stage5a1_exposure_controls")
            raise
        raise ValueError(
            "Stage 5A exposure generation blocked by controls: "
            + ", ".join(unexpected_failures)
        )

    connection.execute("SAVEPOINT stage5a1_exposure")
    try:
        _insert_exposures(connection, exposures)
        _insert_aggregations(connection, aggregations)
        _insert_controls(connection, controls)
        _insert_summary(connection, summary, timestamp_text)
        connection.execute("RELEASE SAVEPOINT stage5a1_exposure")
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT stage5a1_exposure")
        connection.execute("RELEASE SAVEPOINT stage5a1_exposure")
        raise

    return summary
