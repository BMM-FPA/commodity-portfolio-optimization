"""Preflight and reconciliation controls for Stage 5B P&L replay."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timezone
import math
import sqlite3
from typing import Mapping, Sequence

from commodity_analytics.pnl_models import PnlControlRecord
from commodity_analytics.stage5b_config import Stage5BConfig


PNL_CONTROL_NAMES = (
    "stage4_run_eligibility",
    "stage5a_exposure_eligibility",
    "run_identity_consistency",
    "historical_date_coverage",
    "fx_observation_integrity",
    "forward_curve_coverage",
    "base_curve_mapping",
    "market_data_numeric_validity",
    "contract_delivery_reconciliation",
    "pnl_aggregation_reconciliation",
)


@dataclass(frozen=True)
class PnlReplayInputs:
    valuation_run: Mapping[str, object] | None
    stage5a_summary: Mapping[str, object] | None
    contract_exposures: tuple[Mapping[str, object], ...]
    exposure_aggregations: tuple[Mapping[str, object], ...]
    valuation_contract_results: tuple[Mapping[str, object], ...]
    valuation_delivery_results: tuple[Mapping[str, object], ...]
    calendar_dates: tuple[str, ...]
    forward_curves: tuple[Mapping[str, object], ...]
    fx_rates: tuple[Mapping[str, object], ...]
    controls: tuple[PnlControlRecord, ...]


def _row_dict(cursor: sqlite3.Cursor, row: tuple[object, ...]) -> dict[str, object]:
    return {
        column[0]: value
        for column, value in zip(cursor.description or (), row, strict=True)
    }


def _fetchall(
    connection: sqlite3.Connection,
    query: str,
    parameters: Sequence[object] = (),
) -> tuple[Mapping[str, object], ...]:
    cursor = connection.execute(query, parameters)
    return tuple(_row_dict(cursor, row) for row in cursor.fetchall())


def _finite_positive(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def _finite_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _close(left: object, right: object, tolerance: float) -> bool:
    return (
        _finite_number(left)
        and _finite_number(right)
        and abs(float(left) - float(right)) <= tolerance
    )


def _weekday_dates_are_consecutive(values: Sequence[str]) -> bool:
    if not values:
        return False
    try:
        dates = [date.fromisoformat(value) for value in values]
    except ValueError:
        return False
    for previous, current in zip(dates, dates[1:], strict=False):
        days = (current - previous).days
        if days not in (1, 3) or current <= previous:
            return False
        if previous.weekday() == 4 and days != 3:
            return False
        if previous.weekday() != 4 and days != 1:
            return False
        if current.weekday() >= 5:
            return False
    return all(value.weekday() < 5 for value in dates)


def _delivery_month_for_rank(valuation_date: str, rank: int) -> str:
    valuation = date.fromisoformat(valuation_date)
    month_index = valuation.year * 12 + valuation.month - 1 + rank
    year, month_zero_index = divmod(month_index, 12)
    return date(year, month_zero_index + 1, 1).isoformat()


def _control(
    run_id: str,
    name: str,
    dataset: str,
    passed: bool,
    expected: object,
    observed: object,
    checked_at: str,
    failure: str,
) -> PnlControlRecord:
    return {
        "run_id": run_id,
        "control_name": name,
        "dataset_name": dataset,
        "severity": "BLOCKING",
        "expected_value": str(expected),
        "observed_value": str(observed),
        "status": "PASS" if passed else "FAIL",
        "exception_message": None if passed else failure,
        "checked_at": checked_at,
    }


def collect_pnl_preflight(
    connection: sqlite3.Connection,
    run_id: str,
    config: Stage5BConfig,
    checked_at: datetime | None = None,
) -> PnlReplayInputs:
    """Load Stage 5B inputs and evaluate the nine pre-replay controls."""
    timestamp = checked_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    checked_at_text = timestamp.isoformat()
    controls: list[PnlControlRecord] = []

    run_rows = _fetchall(
        connection,
        """
        SELECT
            valuation_runs.run_id,
            valuation_runs.portfolio_id,
            valuation_runs.valuation_date,
            valuation_runs.reporting_currency,
            valuation_runs.configuration_version,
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
    valuation_run = run_rows[0] if len(run_rows) == 1 else None

    exposure_rows = _fetchall(
        connection,
        """
        SELECT
            exposure_run_summary.run_id,
            exposure_run_summary.coverage_status,
            exposure_run_summary.policy_version,
            exposure_run_summary.selected_contract_count,
            exposure_run_summary.valued_contract_count,
            exposure_run_summary.excluded_contract_count,
            exposure_run_summary.unsupported_contract_count,
            exposure_run_summary.blocked_contract_count,
            exposure_run_summary.contract_exposure_count,
            exposure_run_summary.aggregation_count,
            exposure_run_summary.blocking_control_count,
            exposure_run_summary.is_reconciled AS summary_is_reconciled,
            exposure_run_reconciliation.is_reconciled AS view_is_reconciled
        FROM exposure_run_summary
        LEFT JOIN exposure_run_reconciliation USING (run_id)
        WHERE exposure_run_summary.run_id = ?
        """,
        (run_id,),
    )
    stage5a_summary = exposure_rows[0] if len(exposure_rows) == 1 else None

    contract_exposures = _fetchall(
        connection,
        """
        SELECT
            contract_exposures.*,
            contracts.portfolio_id AS source_portfolio_id,
            contracts.book_id AS source_book_id,
            markets.commodity AS source_commodity,
            contracts.market_id AS source_market_id,
            contracts.contract_type AS source_contract_type,
            contracts.contract_status AS source_contract_status,
            contracts.delivery_status AS source_delivery_status,
            contracts.direction AS source_direction,
            contracts.valuation_inclusion_flag AS source_inclusion_flag
        FROM contract_exposures
        JOIN contracts USING (contract_id)
        JOIN markets ON markets.market_id = contracts.market_id
        WHERE contract_exposures.run_id = ?
        ORDER BY contract_exposures.contract_id
        """,
        (run_id,),
    )
    exposure_aggregations = _fetchall(
        connection,
        """
        SELECT *
        FROM exposure_aggregations
        WHERE run_id = ?
        ORDER BY aggregation_level, aggregation_key
        """,
        (run_id,),
    )
    valuation_contract_results = _fetchall(
        connection,
        """
        SELECT *
        FROM valuation_contract_results
        WHERE run_id = ?
        ORDER BY contract_id
        """,
        (run_id,),
    )
    valuation_delivery_results = _fetchall(
        connection,
        """
        SELECT *
        FROM valuation_delivery_results
        WHERE run_id = ?
        ORDER BY contract_id, delivery_month
        """,
        (run_id,),
    )

    start_text = config.historical_start_date.isoformat()
    end_text = config.historical_end_date.isoformat()
    calendar_dates = tuple(
        str(row["calendar_date"])
        for row in _fetchall(
            connection,
            """
            SELECT calendar_date
            FROM calendar
            WHERE calendar_date BETWEEN ? AND ? AND is_business_day = 1
            ORDER BY calendar_date
            """,
            (start_text, end_text),
        )
    )
    forward_curves = _fetchall(
        connection,
        """
        SELECT
            valuation_date,
            market_id,
            delivery_month,
            forward_price_eur_mwh,
            curve_rank,
            generator_version,
            seed_id
        FROM forward_curves
        WHERE valuation_date BETWEEN ? AND ?
        ORDER BY valuation_date, market_id, curve_rank
        """,
        (start_text, end_text),
    )
    fx_rates = _fetchall(
        connection,
        """
        SELECT
            fx_date,
            currency_pair,
            quote_convention,
            rate_chf_per_eur,
            generator_version,
            seed_id
        FROM fx_rates
        WHERE fx_date BETWEEN ? AND ?
        ORDER BY fx_date
        """,
        (start_text, end_text),
    )

    controls.append(
        _control(
            run_id,
            "stage4_run_eligibility",
            "VALUATION",
            valuation_run is not None
            and valuation_run.get("manifest_stage") == "4.2"
            and valuation_run.get("manifest_configuration_version") == "stage4-2.0"
            and valuation_run.get("configuration_version") == "stage4-2.0"
            and valuation_run.get("run_status") == "SUCCESS"
            and valuation_run.get("valuation_coverage_status") in ("FULL", "PARTIAL")
            and valuation_run.get("blocked_contract_count") == 0
            and valuation_run.get("valuation_is_reconciled") == 1,
            "successful, reconciled Stage 4.2 run with no blocked outcomes",
            valuation_run,
            checked_at_text,
            "Stage 4.2 base valuation is missing, failed, blocked, or unreconciled",
        )
    )

    controls.append(
        _control(
            run_id,
            "stage5a_exposure_eligibility",
            "EXPOSURES",
            stage5a_summary is not None
            and stage5a_summary.get("coverage_status") in ("FULL", "PARTIAL")
            and stage5a_summary.get("policy_version") == "stage5a-1.0"
            and stage5a_summary.get("blocked_contract_count") == 0
            and stage5a_summary.get("aggregation_count")
            == len(exposure_aggregations)
            and stage5a_summary.get("blocking_control_count") == 0
            and stage5a_summary.get("summary_is_reconciled") == 1
            and stage5a_summary.get("view_is_reconciled") == 1,
            "reconciled Stage 5A FULL or PARTIAL exposure run",
            stage5a_summary,
            checked_at_text,
            "Stage 5A exposures are missing, failed, blocked, or unreconciled",
        )
    )

    expected_identity = {
        "run_id": run_id,
        "portfolio_id": config.portfolio_id,
        "valuation_date": config.valuation_date.isoformat(),
        "reporting_currency": config.reporting_currency,
    }
    identity_ok = (
        valuation_run is not None
        and all(valuation_run.get(key) == value for key, value in expected_identity.items())
        and all(
            row.get("portfolio_id") == config.portfolio_id
            and row.get("source_portfolio_id") == config.portfolio_id
            for row in contract_exposures
        )
        and len(contract_exposures) == len(valuation_contract_results)
        and len(contract_exposures) > 0
        and all(row.get("run_id") == run_id for row in contract_exposures)
    )
    controls.append(
        _control(
            run_id,
            "run_identity_consistency",
            "RUN",
            identity_ok,
            expected_identity,
            (
                valuation_run,
                len(contract_exposures),
                len(valuation_contract_results),
            ),
            checked_at_text,
            "Run, portfolio, valuation-date, currency, or selected-contract identity differs",
        )
    )

    calendar_ok = (
        len(calendar_dates) == config.expected_business_dates
        and bool(calendar_dates)
        and calendar_dates[0] >= start_text
        and calendar_dates[-1] == end_text
        and _weekday_dates_are_consecutive(calendar_dates)
        and len(calendar_dates) - 1 == config.expected_scenarios
    )
    controls.append(
        _control(
            run_id,
            "historical_date_coverage",
            "CALENDAR",
            calendar_ok,
            f"{config.expected_business_dates} configured weekdays and "
            f"{config.expected_scenarios} adjacent pairs",
            f"{len(calendar_dates)} dates from "
            f"{calendar_dates[0] if calendar_dates else None} to "
            f"{calendar_dates[-1] if calendar_dates else None}",
            checked_at_text,
            "Historical weekday dates are missing or not a complete consecutive sequence",
        )
    )

    fx_by_date = {str(row["fx_date"]): row for row in fx_rates}
    fx_ok = (
        len(fx_rates) == config.expected_fx_records
        and set(fx_by_date) == set(calendar_dates)
        and all(
            row.get("currency_pair") == "EUR/CHF"
            and row.get("quote_convention") == config.fx_quote_convention
            and _finite_positive(row.get("rate_chf_per_eur"))
            and row.get("seed_id") == config.expected_fx_seed
            and row.get("generator_version") == "stage2a-data-1.0"
            for row in fx_rates
        )
    )
    controls.append(
        _control(
            run_id,
            "fx_observation_integrity",
            "HISTORICAL_FX_RATES",
            fx_ok,
            f"{config.expected_fx_records} positive {config.fx_quote_convention} rates "
            f"with seed {config.expected_fx_seed}",
            f"{len(fx_rates)} observations; {len(fx_by_date)} unique dates",
            checked_at_text,
            "FX observations are missing, duplicated, invalid, or use an unexpected seed",
        )
    )

    expected_curve_keys = {
        (day, market, rank)
        for day in calendar_dates
        for market in config.markets
        for rank in range(1, config.forward_ranks + 1)
    }
    curve_by_key: dict[tuple[str, str, int], Mapping[str, object]] = {}
    duplicate_curve_key = False
    for row in forward_curves:
        rank_value = row.get("curve_rank")
        if isinstance(rank_value, int) and not isinstance(rank_value, bool):
            key = (
                str(row["valuation_date"]),
                str(row["market_id"]),
                rank_value,
            )
            duplicate_curve_key = duplicate_curve_key or key in curve_by_key
            curve_by_key[key] = row
    valid_curve_ranks = all(
        isinstance(row.get("curve_rank"), int)
        and not isinstance(row.get("curve_rank"), bool)
        for row in forward_curves
    )
    curve_months_match = all(
        row.get("delivery_month")
        == _delivery_month_for_rank(
            str(row["valuation_date"]), int(row["curve_rank"])
        )
        for row in forward_curves
        if isinstance(row.get("curve_rank"), int)
        and not isinstance(row.get("curve_rank"), bool)
    )
    curves_ok = (
        len(forward_curves) == config.expected_forward_curve_records
        and set(curve_by_key) == expected_curve_keys
        and not duplicate_curve_key
        and valid_curve_ranks
        and curve_months_match
        and all(
            row.get("seed_id") == config.expected_forward_curve_seed
            and row.get("generator_version") == "stage2a-data-1.0"
            for row in forward_curves
        )
    )
    controls.append(
        _control(
            run_id,
            "forward_curve_coverage",
            "HISTORICAL_FORWARD_CURVES",
            curves_ok,
            f"{config.expected_forward_curve_records} rows across configured dates, "
            f"markets, and ranks with seed {config.expected_forward_curve_seed}",
            f"{len(forward_curves)} rows; {len(curve_by_key)} unique date/market/rank keys",
            checked_at_text,
            "Historical forward-curve coverage is missing, duplicated, or unexpected",
        )
    )

    base_month_rows = {
        (str(row["market_id"]), str(row["delivery_month"])): row
        for row in forward_curves
        if row.get("valuation_date") == config.valuation_date.isoformat()
    }
    delivery_mapping_ok = all(
        (
            str(row.get("market_id")),
            str(row.get("delivery_month")),
        )
        in base_month_rows
        and _close(
            row.get("forward_price_eur_mwh"),
            base_month_rows[
                (str(row.get("market_id")), str(row.get("delivery_month")))
            ].get("forward_price_eur_mwh"),
            config.reconciliation_tolerance,
        )
        for row in valuation_delivery_results
    )
    controls.append(
        _control(
            run_id,
            "base_curve_mapping",
            "VALUATION_DELIVERY_RESULTS",
            delivery_mapping_ok,
            "every Stage 4.2 delivery month maps to its valuation-date market curve node",
            f"{len(valuation_delivery_results)} delivery rows; "
            f"{len(base_month_rows)} base market/month nodes",
            checked_at_text,
            "A valued delivery month or base forward price does not map to the curve",
        )
    )

    numeric_ok = (
        len(fx_rates) > 0
        and len(forward_curves) > 0
        and all(_finite_positive(row.get("rate_chf_per_eur")) for row in fx_rates)
        and all(
            _finite_positive(row.get("forward_price_eur_mwh"))
            for row in forward_curves
        )
        and all(
            _finite_positive(row.get("quantity_mwh"))
            and _finite_positive(row.get("fixed_price_eur_mwh"))
            and _finite_positive(row.get("forward_price_eur_mwh"))
            and _finite_positive(row.get("fx_rate_chf_per_eur"))
            for row in valuation_delivery_results
        )
        and all(
            _finite_number(row.get("total_value_eur"))
            and _finite_number(row.get("total_value_chf"))
            for row in valuation_contract_results
            if row.get("outcome_status") == "VALUED"
        )
        and all(
            _finite_number(row.get("net_mwh"))
            and _finite_number(row.get("buy_quantity_mwh"))
            and _finite_number(row.get("sell_quantity_mwh"))
            and _finite_number(row.get("gross_positive_mwh"))
            and _finite_number(row.get("gross_negative_mwh"))
            and _finite_number(row.get("absolute_gross_mwh"))
            and (
                row.get("outcome_status") != "VALUED"
                or (
                    _finite_number(row.get("net_value_eur"))
                    and _finite_number(row.get("net_value_chf"))
                )
            )
            for row in contract_exposures
        )
    )
    controls.append(
        _control(
            run_id,
            "market_data_numeric_validity",
            "MARKET_DATA",
            numeric_ok,
            "all required prices, quantities, and FX rates finite and positive",
            f"{len(forward_curves)} forward and {len(fx_rates)} FX rows checked",
            checked_at_text,
            "Market inputs or valued delivery components contain invalid numeric values",
        )
    )

    result_by_contract = {
        str(row["contract_id"]): row for row in valuation_contract_results
    }
    exposure_by_contract = {
        str(row["contract_id"]): row for row in contract_exposures
    }
    delivery_by_contract: dict[str, list[Mapping[str, object]]] = {}
    for row in valuation_delivery_results:
        delivery_by_contract.setdefault(str(row["contract_id"]), []).append(row)

    stage4_counts = {
        "VALUED": 0,
        "EXCLUDED": 0,
        "UNSUPPORTED": 0,
        "BLOCKED": 0,
    }
    reconciliation_ok = (
        len(result_by_contract) == len(valuation_contract_results)
        and set(result_by_contract) == set(exposure_by_contract)
        and stage5a_summary is not None
        and stage5a_summary.get("selected_contract_count")
        == len(valuation_contract_results)
        and stage5a_summary.get("contract_exposure_count")
        == len(contract_exposures)
    )
    for contract_id, result in result_by_contract.items():
        status = str(result.get("outcome_status"))
        if status in stage4_counts:
            stage4_counts[status] += 1
        exposure = exposure_by_contract.get(contract_id)
        if exposure is None:
            reconciliation_ok = False
            continue
        reconciliation_ok = reconciliation_ok and (
            exposure.get("outcome_status") == status
            and exposure.get("book_id") == exposure.get("source_book_id")
            and exposure.get("commodity") == exposure.get("source_commodity")
            and exposure.get("market_id") == exposure.get("source_market_id")
            and exposure.get("contract_type") == exposure.get("source_contract_type")
            and exposure.get("contract_status")
            == exposure.get("source_contract_status")
            and exposure.get("delivery_status")
            == exposure.get("source_delivery_status")
            and exposure.get("direction") == exposure.get("source_direction")
            and exposure.get("valuation_inclusion_flag")
            == exposure.get("source_inclusion_flag")
        )
        components = delivery_by_contract.get(contract_id, [])
        if status == "VALUED":
            expected_mwh = sum(
                float(component["quantity_mwh"])
                * int(component["direction_sign"])
                for component in components
            )
            component_eur = sum(float(component["value_eur"]) for component in components)
            component_chf = sum(float(component["value_chf"]) for component in components)
            reconciliation_ok = reconciliation_ok and bool(components) and (
                _close(exposure.get("net_mwh"), expected_mwh, config.reconciliation_tolerance)
                and _close(result.get("total_value_eur"), component_eur,
                           config.reconciliation_tolerance)
                and _close(result.get("total_value_chf"), component_chf,
                           config.reconciliation_tolerance)
                and _close(exposure.get("net_value_eur"), component_eur,
                           config.reconciliation_tolerance)
                and _close(exposure.get("net_value_chf"), component_chf,
                           config.reconciliation_tolerance)
            )
        else:
            reconciliation_ok = reconciliation_ok and not components

    if stage5a_summary is not None:
        reconciliation_ok = reconciliation_ok and all(
            stage5a_summary.get(f"{status.lower()}_contract_count") == count
            for status, count in stage4_counts.items()
        )
    aggregation_fields = {
        "PORTFOLIO": "portfolio_id",
        "BOOK": "book_id",
        "COMMODITY": "commodity",
        "MARKET": "market_id",
        "DIRECTION": "direction",
        "CONTRACT_STATUS": "contract_status",
    }
    expected_aggregations: dict[
        tuple[str, str], list[Mapping[str, object]]
    ] = {}
    for exposure in contract_exposures:
        for level, field in aggregation_fields.items():
            key = (level, str(exposure[field]))
            expected_aggregations.setdefault(key, []).append(exposure)
    observed_aggregations = {
        (str(row["aggregation_level"]), str(row["aggregation_key"])): row
        for row in exposure_aggregations
    }
    aggregation_ok = set(observed_aggregations) == set(expected_aggregations)
    for key, members in expected_aggregations.items():
        aggregate = observed_aggregations.get(key)
        if aggregate is None:
            aggregation_ok = False
            continue
        member_counts = Counter(str(member["outcome_status"]) for member in members)
        expected_net_mwh = sum(float(member["net_mwh"]) for member in members)
        valued_members = [
            member for member in members if member["outcome_status"] == "VALUED"
        ]
        expected_eur = sum(float(member["net_value_eur"]) for member in valued_members)
        expected_chf = sum(float(member["net_value_chf"]) for member in valued_members)
        observed_eur = aggregate.get("net_value_eur")
        observed_chf = aggregate.get("net_value_chf")
        aggregation_ok = aggregation_ok and (
            aggregate.get("contract_count") == len(members)
            and aggregate.get("valued_contract_count") == member_counts["VALUED"]
            and aggregate.get("excluded_contract_count") == member_counts["EXCLUDED"]
            and aggregate.get("unsupported_contract_count")
            == member_counts["UNSUPPORTED"]
            and aggregate.get("blocked_contract_count") == member_counts["BLOCKED"]
            and _close(
                aggregate.get("net_mwh"),
                expected_net_mwh,
                config.reconciliation_tolerance,
            )
            and (
                _close(
                    observed_eur,
                    expected_eur,
                    config.reconciliation_tolerance,
                )
                or (
                    observed_eur is None
                    and abs(expected_eur) <= config.reconciliation_tolerance
                )
            )
            and (
                _close(
                    observed_chf,
                    expected_chf,
                    config.reconciliation_tolerance,
                )
                or (
                    observed_chf is None
                    and abs(expected_chf) <= config.reconciliation_tolerance
                )
            )
        )
    reconciliation_ok = reconciliation_ok and aggregation_ok
    controls.append(
        _control(
            run_id,
            "contract_delivery_reconciliation",
            "VALUATION_AND_EXPOSURES",
            reconciliation_ok,
            "Stage 4.2 outcomes, Stage 5A exposures, and delivery totals reconcile",
            f"results={len(valuation_contract_results)}; "
            f"exposures={len(contract_exposures)}; "
            f"deliveries={len(valuation_delivery_results)}; "
            f"exposure_aggregations={len(exposure_aggregations)}; "
            f"counts={stage4_counts}",
            checked_at_text,
            "Stage 4.2 results, Stage 5A exposures, or delivery totals do not reconcile",
        )
    )

    return PnlReplayInputs(
        valuation_run=valuation_run,
        stage5a_summary=stage5a_summary,
        contract_exposures=contract_exposures,
        exposure_aggregations=exposure_aggregations,
        valuation_contract_results=valuation_contract_results,
        valuation_delivery_results=valuation_delivery_results,
        calendar_dates=calendar_dates,
        forward_curves=forward_curves,
        fx_rates=fx_rates,
        controls=tuple(controls),
    )
