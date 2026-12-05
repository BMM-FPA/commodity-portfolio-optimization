"""Reconciliation helpers for Stage 5A exposure generation."""

from __future__ import annotations

from collections import Counter, defaultdict
import math
from typing import Iterable, Mapping

from commodity_analytics.exposure_models import (
    AggregationLevel,
    ContractExposure,
    ExposureAggregation,
    ExposureControlRecord,
)


EXPOSURE_CONTROL_NAMES = (
    "valuation_run_eligibility",
    "stage_configuration_alignment",
    "contract_population_completeness",
    "contract_metadata_consistency",
    "delivery_schedule_integrity",
    "unit_direction_validity",
    "valuation_outcome_consistency",
    "valued_delivery_quantity_reconciliation",
    "valuation_amount_fx_reconciliation",
    "numeric_finiteness",
    "dimension_aggregation_reconciliation",
    "run_summary_reconciliation",
)

AGGREGATION_COLUMNS: Mapping[
    AggregationLevel, tuple[str, str | None]
] = {
    "PORTFOLIO": ("portfolio_id", None),
    "BOOK": ("book_id", None),
    "COMMODITY": ("commodity", "commodity"),
    "MARKET": ("market_id", "commodity"),
    "DIRECTION": ("direction", None),
    "CONTRACT_STATUS": ("contract_status", None),
}


def finite_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def close(left: object, right: object, tolerance: float = 1e-9) -> bool:
    return (
        finite_number(left)
        and finite_number(right)
        and abs(float(left) - float(right)) <= tolerance
    )


def make_control(
    run_id: str,
    name: str,
    dataset: str,
    passed: bool,
    expected: object,
    observed: object,
    checked_at: str,
    failure: str,
) -> ExposureControlRecord:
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


def aggregate_exposures(
    records: Iterable[ContractExposure],
) -> tuple[ExposureAggregation, ...]:
    """Aggregate contract exposures across all approved Stage 5A dimensions."""
    exposures = tuple(records)
    grouped: dict[
        tuple[AggregationLevel, str], list[ContractExposure]
    ] = defaultdict(list)

    for exposure in exposures:
        for level, (attribute, _) in AGGREGATION_COLUMNS.items():
            grouped[(level, str(getattr(exposure, attribute)))].append(exposure)

    aggregations: list[ExposureAggregation] = []
    for (level, key), members in sorted(grouped.items()):
        _, commodity_attribute = AGGREGATION_COLUMNS[level]
        commodity = (
            str(getattr(members[0], commodity_attribute))
            if commodity_attribute is not None
            else None
        )
        counts = Counter(member.outcome_status for member in members)
        valued = [member for member in members if member.outcome_status == "VALUED"]
        aggregation = ExposureAggregation(
            run_id=members[0].run_id,
            aggregation_level=level,
            aggregation_key=key,
            commodity=commodity,
            contract_count=len(members),
            valued_contract_count=counts["VALUED"],
            excluded_contract_count=counts["EXCLUDED"],
            unsupported_contract_count=counts["UNSUPPORTED"],
            blocked_contract_count=counts["BLOCKED"],
            buy_quantity_mwh=sum(member.buy_quantity_mwh for member in members),
            sell_quantity_mwh=sum(member.sell_quantity_mwh for member in members),
            gross_positive_mwh=sum(member.gross_positive_mwh for member in members),
            gross_negative_mwh=sum(member.gross_negative_mwh for member in members),
            net_mwh=sum(member.net_mwh for member in members),
            absolute_gross_mwh=sum(member.absolute_gross_mwh for member in members),
            gross_positive_value_eur=(
                sum(float(member.gross_positive_value_eur) for member in valued)
                if valued
                else None
            ),
            gross_negative_value_eur=(
                sum(float(member.gross_negative_value_eur) for member in valued)
                if valued
                else None
            ),
            net_value_eur=(
                sum(float(member.net_value_eur) for member in valued)
                if valued
                else None
            ),
            net_value_chf=(
                sum(float(member.net_value_chf) for member in valued)
                if valued
                else None
            ),
        )
        aggregations.append(aggregation)
    return tuple(aggregations)


def aggregation_reconciles(
    records: Iterable[ContractExposure],
    aggregations: Iterable[ExposureAggregation],
    tolerance: float = 1e-9,
) -> bool:
    """Check that the exact dimension groups and their measures reconcile."""
    exposures = tuple(records)
    observed = {
        (row.aggregation_level, row.aggregation_key): row
        for row in aggregations
    }
    expected: dict[
        tuple[AggregationLevel, str], list[ContractExposure]
    ] = defaultdict(list)
    for exposure in exposures:
        for level, (attribute, _) in AGGREGATION_COLUMNS.items():
            expected[(level, str(getattr(exposure, attribute)))].append(exposure)

    if set(expected) != set(observed):
        return False

    for key, members in expected.items():
        aggregate = observed[key]
        counts = Counter(member.outcome_status for member in members)
        valued = [member for member in members if member.outcome_status == "VALUED"]
        expected_values = {
            "gross_positive_value_eur": (
                sum(float(member.gross_positive_value_eur) for member in valued)
                if valued
                else None
            ),
            "gross_negative_value_eur": (
                sum(float(member.gross_negative_value_eur) for member in valued)
                if valued
                else None
            ),
            "net_value_eur": (
                sum(float(member.net_value_eur) for member in valued)
                if valued
                else None
            ),
            "net_value_chf": (
                sum(float(member.net_value_chf) for member in valued)
                if valued
                else None
            ),
        }
        expected_values_match = all(
            (
                getattr(aggregate, field) is None
                and expected_value is None
            )
            or close(
                getattr(aggregate, field),
                expected_value,
                tolerance,
            )
            for field, expected_value in expected_values.items()
        )
        if not (
            aggregate.contract_count == len(members)
            and aggregate.valued_contract_count == counts["VALUED"]
            and aggregate.excluded_contract_count == counts["EXCLUDED"]
            and aggregate.unsupported_contract_count == counts["UNSUPPORTED"]
            and aggregate.blocked_contract_count == counts["BLOCKED"]
            and close(
                aggregate.buy_quantity_mwh,
                sum(member.buy_quantity_mwh for member in members),
                tolerance,
            )
            and close(
                aggregate.sell_quantity_mwh,
                sum(member.sell_quantity_mwh for member in members),
                tolerance,
            )
            and close(
                aggregate.gross_positive_mwh,
                sum(member.gross_positive_mwh for member in members),
                tolerance,
            )
            and close(
                aggregate.gross_negative_mwh,
                sum(member.gross_negative_mwh for member in members),
                tolerance,
            )
            and close(
                aggregate.net_mwh,
                sum(member.net_mwh for member in members),
                tolerance,
            )
            and close(
                aggregate.absolute_gross_mwh,
                sum(member.absolute_gross_mwh for member in members),
                tolerance,
            )
            and expected_values_match
        ):
            return False
    return True
