"""Preflight and input-count reconciliation controls for Stage 4.1."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import math
import sqlite3
from typing import Final

from commodity_analytics.stage3_config import Stage3Config
from commodity_analytics.stage4_config import Stage4Config
from commodity_analytics.valuation_models import (
    ValuationControlRecord,
    ValuationInputProvenance,
    ValuationRunMetadata,
)


@dataclass(frozen=True)
class ValuationCoverageReport:
    """Verification result for a Stage 4.2 valuation run."""

    run_id: str
    coverage_status: str
    manifest_status: str
    reconciled: bool
    selected_contract_count: int
    valued_contract_count: int
    excluded_contract_count: int
    unsupported_contract_count: int
    blocked_contract_count: int
    blocking_control_count: int
    controls: tuple[ValuationControlRecord, ...]


REQUIRED_VALUATION_INPUTS: Final[tuple[str, ...]] = (
    "CONTRACTS",
    "FORWARD_CURVES",
    "SPOT_SETTLEMENT",
    "FX_RATES",
)


def _checked_at(value: datetime | None) -> datetime:
    return value if value is not None else datetime.now(timezone.utc)


def _control(
    *,
    run_id: str,
    check_name: str,
    dataset_name: str,
    passed: bool,
    expected_value: object,
    observed_value: object,
    checked_at: datetime,
    failure_reason: str,
) -> ValuationControlRecord:
    return {
        "run_id": run_id,
        "check_name": check_name,
        "dataset_name": dataset_name,
        "severity": "BLOCKING",
        "expected_value": str(expected_value),
        "observed_value": str(observed_value),
        "status": "PASS" if passed else "FAIL",
        "exception_message": None if passed else failure_reason,
        "checked_at": checked_at,
    }


def _is_non_negative_integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def validate_valuation_preflight(
    stage4_config: Stage4Config,
    stage3_config: Stage3Config,
    run_metadata: ValuationRunMetadata,
    input_provenance: Sequence[ValuationInputProvenance],
    checked_at: datetime | None = None,
) -> list[ValuationControlRecord]:
    """Return blocking preflight outcomes for config, run, and required inputs."""
    timestamp = _checked_at(checked_at)
    run_id_value = run_metadata.get("run_id")
    run_id = run_id_value if isinstance(run_id_value, str) else "UNKNOWN_RUN"
    controls: list[ValuationControlRecord] = []

    controls.append(
        _control(
            run_id=run_id,
            check_name="RUN_IDENTITY",
            dataset_name="RUN",
            passed=isinstance(run_id_value, str) and bool(run_id_value.strip()),
            expected_value="non-empty run_id",
            observed_value=run_id_value,
            checked_at=timestamp,
            failure_reason="Run metadata must contain a non-empty run_id",
        )
    )

    controls.append(
        _control(
            run_id=run_id,
            check_name="STAGE_CONFIGURATION",
            dataset_name="CONFIGURATION",
            passed=(
                stage4_config.stage == "4.1"
                and stage4_config.configuration_version == "stage4-1.0"
                and run_metadata.get("stage") == stage4_config.stage
                and run_metadata.get("configuration_version")
                == stage4_config.configuration_version
            ),
            expected_value="stage=4.1; configuration_version=stage4-1.0",
            observed_value=(
                f"config_stage={stage4_config.stage}; "
                f"config_version={stage4_config.configuration_version}; "
                f"run_stage={run_metadata.get('stage')}; "
                f"run_version={run_metadata.get('configuration_version')}"
            ),
            checked_at=timestamp,
            failure_reason="Stage 4 configuration and run metadata are inconsistent",
        )
    )

    controls.append(
        _control(
            run_id=run_id,
            check_name="PORTFOLIO_IDENTITY",
            dataset_name="PORTFOLIO",
            passed=(
                stage4_config.portfolio_id == stage3_config.portfolio_id
                and run_metadata.get("portfolio_id") == stage4_config.portfolio_id
            ),
            expected_value=stage3_config.portfolio_id,
            observed_value=(
                f"stage4={stage4_config.portfolio_id}; "
                f"stage3={stage3_config.portfolio_id}; "
                f"run={run_metadata.get('portfolio_id')}"
            ),
            checked_at=timestamp,
            failure_reason="Portfolio identity differs across Stage 3, Stage 4, or run",
        )
    )

    controls.append(
        _control(
            run_id=run_id,
            check_name="VALUATION_DATE",
            dataset_name="CONFIGURATION",
            passed=(
                stage4_config.valuation_date == stage3_config.valuation_date
                and run_metadata.get("valuation_date")
                == stage4_config.valuation_date
            ),
            expected_value=stage3_config.valuation_date.isoformat(),
            observed_value=(
                f"stage4={stage4_config.valuation_date}; "
                f"stage3={stage3_config.valuation_date}; "
                f"run={run_metadata.get('valuation_date')}"
            ),
            checked_at=timestamp,
            failure_reason="Valuation date differs across Stage 3, Stage 4, or run",
        )
    )

    expected_conventions = {
        "reporting_currency": stage3_config.reporting_currency,
        "energy_unit": stage3_config.energy_unit,
        "commodity_price_currency": stage3_config.commodity_price_currency,
        "commodity_price_unit": stage3_config.commodity_price_unit,
    }
    observed_conventions = {
        "reporting_currency": stage4_config.reporting_currency,
        "energy_unit": stage4_config.energy_unit,
        "commodity_price_currency": stage4_config.commodity_price_currency,
        "commodity_price_unit": stage4_config.commodity_price_unit,
    }
    conventions_match = (
        expected_conventions == observed_conventions
        and run_metadata.get("reporting_currency")
        == stage4_config.reporting_currency
        and stage4_config.fx_quote_convention == "CHF_PER_EUR"
    )
    controls.append(
        _control(
            run_id=run_id,
            check_name="CURRENCY_AND_UNIT_CONVENTIONS",
            dataset_name="CONFIGURATION",
            passed=conventions_match,
            expected_value=(
                f"{expected_conventions}; fx_quote_convention=CHF_PER_EUR"
            ),
            observed_value=(
                f"{observed_conventions}; "
                f"run_reporting_currency={run_metadata.get('reporting_currency')}; "
                f"fx_quote_convention={stage4_config.fx_quote_convention}"
            ),
            checked_at=timestamp,
            failure_reason="Currency or unit conventions differ from Stage 3",
        )
    )

    provenance_by_dataset: dict[str, list[ValuationInputProvenance]] = {}
    for record in input_provenance:
        dataset_value = record.get("dataset_name")
        if isinstance(dataset_value, str):
            provenance_by_dataset.setdefault(dataset_value, []).append(record)

    for dataset_name in REQUIRED_VALUATION_INPUTS:
        records = provenance_by_dataset.get(dataset_name, [])
        controls.append(
            _control(
                run_id=run_id,
                check_name="REQUIRED_INPUT_PRESENCE",
                dataset_name=dataset_name,
                passed=len(records) == 1,
                expected_value="exactly one provenance record",
                observed_value=f"{len(records)} provenance records",
                checked_at=timestamp,
                failure_reason=(
                    "Required contract or market-data input is missing or duplicated"
                ),
            )
        )
        for record in records:
            record_run_id = record.get("run_id")
            as_of_date = record.get("as_of_date")
            source_version = record.get("source_version")
            record_count = record.get("record_count")
            seed_id = record.get("seed_id")
            fingerprint = record.get("content_fingerprint")

            valid_seed = seed_id is None or _is_non_negative_integer(seed_id)
            valid_fingerprint = fingerprint is None or (
                isinstance(fingerprint, str) and bool(fingerprint.strip())
            )
            provenance_complete = (
                record_run_id == run_id
                and as_of_date == stage4_config.valuation_date
                and isinstance(source_version, str)
                and bool(source_version.strip())
                and _is_non_negative_integer(record_count)
                and record_count > 0
                and valid_seed
                and valid_fingerprint
            )
            controls.append(
                _control(
                    run_id=run_id,
                    check_name="INPUT_PROVENANCE_COMPLETENESS",
                    dataset_name=dataset_name,
                    passed=provenance_complete,
                    expected_value=(
                        f"run_id={run_id}; "
                        f"as_of_date={stage4_config.valuation_date}; "
                        "non-empty source_version; positive record_count; "
                        "valid optional seed/fingerprint"
                    ),
                    observed_value=(
                        f"run_id={record_run_id}; as_of_date={as_of_date}; "
                        f"source_version={source_version}; record_count={record_count}; "
                        f"seed_id={seed_id}; content_fingerprint={fingerprint}"
                    ),
                    checked_at=timestamp,
                    failure_reason=(
                        "Required input provenance is incomplete or inconsistent"
                    ),
                )
            )

    return controls


def reconcile_valuation_input_counts(
    input_provenance: Sequence[ValuationInputProvenance],
    expected_record_counts: Mapping[str, int],
    run_id: str,
    checked_at: datetime | None = None,
) -> list[ValuationControlRecord]:
    """Compare input provenance counts to expected counts without valuing data."""
    timestamp = _checked_at(checked_at)
    provenance_by_dataset: dict[str, list[ValuationInputProvenance]] = {}
    for record in input_provenance:
        dataset_value = record.get("dataset_name")
        if isinstance(dataset_value, str):
            provenance_by_dataset.setdefault(dataset_value, []).append(record)

    controls: list[ValuationControlRecord] = []
    for dataset_name in REQUIRED_VALUATION_INPUTS:
        expected_count = expected_record_counts.get(dataset_name)
        records = provenance_by_dataset.get(dataset_name, [])
        valid_expected = _is_non_negative_integer(expected_count)
        exactly_one_record = len(records) == 1
        observed_count = (
            records[0].get("record_count") if exactly_one_record else None
        )
        count_matches = (
            valid_expected
            and exactly_one_record
            and records[0].get("run_id") == run_id
            and _is_non_negative_integer(observed_count)
            and observed_count == expected_count
        )
        controls.append(
            _control(
                run_id=run_id,
                check_name="INPUT_RECORD_COUNT_RECONCILIATION",
                dataset_name=dataset_name,
                passed=bool(count_matches),
                expected_value=expected_count,
                observed_value=(
                    f"run_id={records[0].get('run_id')}; "
                    f"record_count={observed_count}"
                    if exactly_one_record
                    else f"{len(records)} provenance records"
                ),
                checked_at=timestamp,
                failure_reason=(
                    "Input provenance record count is missing, invalid, or "
                    "does not reconcile to the expected count"
                ),
            )
        )
    return controls


def _run_control(
    run_id: str,
    check_name: str,
    dataset_name: str,
    passed: bool,
    expected_value: object,
    observed_value: object,
    checked_at: datetime,
    failure_reason: str,
) -> ValuationControlRecord:
    return _control(
        run_id=run_id,
        check_name=check_name,
        dataset_name=dataset_name,
        passed=passed,
        expected_value=expected_value,
        observed_value=observed_value,
        checked_at=checked_at,
        failure_reason=failure_reason,
    )


def _result_count(connection: sqlite3.Connection, sql: str, params: tuple[object, ...]) -> int:
    row = connection.execute(sql, params).fetchone()
    if row is None:
        return 0
    return int(row[0])


def _persist_control(
    connection: sqlite3.Connection,
    control: ValuationControlRecord,
) -> None:
    if control["status"] == "PASS":
        return
    manifest = connection.execute(
        "SELECT 1 FROM run_manifest WHERE run_id = ?",
        (control["run_id"],),
    ).fetchone()
    if manifest is None:
        return
    checked_at = control["checked_at"].isoformat()
    validation_id = (
        f"{control['run_id']}:STAGE42D:"
        f"{control['check_name']}:{control['dataset_name']}"
    )
    connection.execute(
        """
        INSERT OR REPLACE INTO validation_results (
            validation_result_id, run_id, dataset_name, check_name, severity,
            expected_value, observed_value, status, exception_message, checked_at
        ) VALUES (?, ?, ?, ?, 'BLOCKING', ?, ?, 'FAIL', ?, ?)
        """,
        (
            validation_id,
            control["run_id"],
            control["dataset_name"],
            control["check_name"],
            control["expected_value"],
            control["observed_value"],
            control["exception_message"],
            checked_at,
        ),
    )


def verify_contract_outcome_reconciliation(
    connection: sqlite3.Connection,
    run_id: str,
    selected_contract_count: int | None = None,
    checked_at: datetime | None = None,
) -> list[ValuationControlRecord]:
    """Reconcile selected-contract population and Stage 4.2 outcome counts."""
    timestamp = _checked_at(checked_at)
    summary = connection.execute(
        """
        SELECT
            selected_contract_count,
            valued_contract_count,
            excluded_contract_count,
            unsupported_contract_count,
            blocked_contract_count
        FROM valuation_run_summary
        WHERE run_id = ?
        """,
        (run_id,),
    ).fetchone()

    actual = connection.execute(
        """
        SELECT
            COUNT(*),
            SUM(CASE WHEN outcome_status = 'VALUED' THEN 1 ELSE 0 END),
            SUM(CASE WHEN outcome_status = 'EXCLUDED' THEN 1 ELSE 0 END),
            SUM(CASE WHEN outcome_status = 'UNSUPPORTED' THEN 1 ELSE 0 END),
            SUM(CASE WHEN outcome_status = 'BLOCKED' THEN 1 ELSE 0 END)
        FROM valuation_contract_results
        WHERE run_id = ?
        """,
        (run_id,),
    ).fetchone()
    actual_counts = tuple(
        int(value or 0) for value in (actual or (0, 0, 0, 0, 0))
    )

    if selected_contract_count is None:
        selected_contract_count = (
            int(summary[0]) if summary is not None else actual_counts[0]
        )

    controls: list[ValuationControlRecord] = []
    controls.append(
        _run_control(
            run_id=run_id,
            check_name="CONTRACT_RESULT_POPULATION",
            dataset_name="VALUATION_CONTRACTS",
            passed=(
                _is_non_negative_integer(selected_contract_count)
                and actual_counts[0] == selected_contract_count
            ),
            expected_value=f"{selected_contract_count} contract outcomes",
            observed_value=f"{actual_counts[0]} contract outcomes",
            checked_at=timestamp,
            failure_reason="Contract outcome population does not reconcile",
        )
    )

    outcome_labels = (
        "VALUED",
        "EXCLUDED",
        "UNSUPPORTED",
        "BLOCKED",
    )
    for index, label in enumerate(outcome_labels, start=1):
        controls.append(
            _run_control(
                run_id=run_id,
                check_name=f"{label}_OUTCOME_COUNT",
                dataset_name="VALUATION_CONTRACTS",
                passed=(
                    summary is not None
                    and int(summary[index]) == actual_counts[index]
                ),
                expected_value=(
                    int(summary[index]) if summary is not None else "run summary"
                ),
                observed_value=actual_counts[index],
                checked_at=timestamp,
                failure_reason=f"{label} outcome count differs from run summary",
            )
        )

    controls.append(
        _run_control(
            run_id=run_id,
            check_name="OUTCOME_COUNT_TOTAL",
            dataset_name="VALUATION_CONTRACTS",
            passed=sum(actual_counts[1:]) == actual_counts[0],
            expected_value=f"sum outcomes = {actual_counts[0]}",
            observed_value=f"sum outcomes = {sum(actual_counts[1:])}",
            checked_at=timestamp,
            failure_reason="Valued, excluded, unsupported and blocked outcomes do not sum to the population",
        )
    )

    for control in controls:
        _persist_control(connection, control)
    return controls


def reconcile_contract_outcomes(
    connection: sqlite3.Connection,
    run_id: str,
    selected_contract_count: int | None = None,
    checked_at: datetime | None = None,
) -> list[ValuationControlRecord]:
    """Compatibility name for contract-outcome reconciliation."""
    return verify_contract_outcome_reconciliation(
        connection,
        run_id,
        selected_contract_count,
        checked_at,
    )


def verify_lifecycle_reconciliation(
    connection: sqlite3.Connection,
    run_id: str,
    checked_at: datetime | None = None,
) -> list[ValuationControlRecord]:
    """Verify manifest lifecycle, run summary coverage and lifecycle outcomes."""
    timestamp = _checked_at(checked_at)
    row = connection.execute(
        """
        SELECT
            run_manifest.run_status,
            run_manifest.stage,
            run_manifest.configuration_version,
            valuation_runs.portfolio_id,
            valuation_runs.valuation_date,
            valuation_runs.reporting_currency,
            valuation_runs.configuration_version,
            valuation_run_summary.coverage_status,
            valuation_run_summary.valued_contract_count,
            valuation_run_summary.unsupported_contract_count,
            valuation_run_summary.blocked_contract_count
        FROM valuation_runs
        JOIN run_manifest USING (run_id)
        LEFT JOIN valuation_run_summary USING (run_id)
        WHERE valuation_runs.run_id = ?
        """,
        (run_id,),
    ).fetchone()
    if row is None:
        return [
            _run_control(
                run_id=run_id,
                check_name="VALUATION_RUN_EXISTS",
                dataset_name="RUN",
                passed=False,
                expected_value="one valuation run",
                observed_value="missing",
                checked_at=timestamp,
                failure_reason="Valuation run or manifest is missing",
            )
        ]

    manifest_status = str(row[0])
    coverage_status = row[7]
    expected_manifest = (
        "FAILED"
        if coverage_status == "FAILED"
        else "SUCCESS"
        if coverage_status in ("FULL", "PARTIAL")
        else None
    )
    controls = [
        _run_control(
            run_id=run_id,
            check_name="STAGE42_MANIFEST_COMPATIBILITY",
            dataset_name="RUN",
            passed=row[1] == "4.2" and row[2] == "stage4-2.0"
            and row[6] == "stage4-2.0",
            expected_value="stage=4.2; configuration=stage4-2.0",
            observed_value=f"stage={row[1]}; manifest={row[2]}; run={row[6]}",
            checked_at=timestamp,
            failure_reason="Valuation run manifest is incompatible with Stage 4.2",
        ),
        _run_control(
            run_id=run_id,
            check_name="LIFECYCLE_COVERAGE_AGREEMENT",
            dataset_name="RUN",
            passed=coverage_status is not None and manifest_status == expected_manifest,
            expected_value=expected_manifest,
            observed_value=f"manifest={manifest_status}; coverage={coverage_status}",
            checked_at=timestamp,
            failure_reason="Manifest status and coverage status disagree",
        ),
        _run_control(
            run_id=run_id,
            check_name="PARTIAL_COVERAGE_OUTCOME",
            dataset_name="COVERAGE",
            passed=not (
                coverage_status == "PARTIAL"
                and int(row[9] or 0) == 0
            ),
            expected_value="PARTIAL only with unsupported open outcomes",
            observed_value=f"coverage={coverage_status}; unsupported={row[9]}",
            checked_at=timestamp,
            failure_reason="PARTIAL coverage has no unsupported open outcome",
        ),
        _run_control(
            run_id=run_id,
            check_name="FAILED_COVERAGE_OUTCOME",
            dataset_name="COVERAGE",
            passed=not (
                coverage_status == "FAILED"
                and int(row[10] or 0) == 0
                and _result_count(
                    connection,
                    """
                    SELECT COUNT(*)
                    FROM validation_results
                    WHERE run_id = ? AND severity = 'BLOCKING' AND status = 'FAIL'
                    """,
                    (run_id,),
                ) == 0
            ),
            expected_value="FAILED with blocked outcomes or blocking evidence",
            observed_value=f"coverage={coverage_status}; blocked={row[10]}",
            checked_at=timestamp,
            failure_reason="FAILED coverage has neither a blocked outcome nor blocking evidence",
        ),
    ]
    for control in controls:
        _persist_control(connection, control)
    return controls


def verify_valuation_result_reconciliation(
    connection: sqlite3.Connection,
    run_id: str,
    tolerance: float = 1e-9,
    checked_at: datetime | None = None,
) -> list[ValuationControlRecord]:
    """Verify delivery components, contract totals and source references."""
    timestamp = _checked_at(checked_at)
    if not isinstance(tolerance, (int, float)) or isinstance(tolerance, bool):
        tolerance = -1.0
    tolerance = float(tolerance)
    valid_tolerance = math.isfinite(tolerance) and tolerance >= 0

    controls: list[ValuationControlRecord] = []
    contract_rows = connection.execute(
        """
        SELECT
            contract_id,
            outcome_status,
            total_value_eur,
            total_value_chf
        FROM valuation_contract_results
        WHERE run_id = ?
        """,
        (run_id,),
    ).fetchall()

    missing_valued = 0
    non_valued_with_components = 0
    eur_mismatches = 0
    chf_mismatches = 0
    conversion_mismatches = 0
    orphan_or_invalid = 0

    for contract_id, outcome, contract_eur, contract_chf in contract_rows:
        components = connection.execute(
            """
            SELECT
                valuation_date,
                delivery_month,
                market_id,
                quantity_mwh,
                fixed_price_eur_mwh,
                forward_price_eur_mwh,
                direction_sign,
                fx_date,
                fx_rate_chf_per_eur,
                value_eur,
                value_chf
            FROM valuation_delivery_results
            WHERE run_id = ? AND contract_id = ?
            """,
            (run_id, contract_id),
        ).fetchall()

        if outcome == "VALUED":
            if not components:
                missing_valued += 1
            if not valid_tolerance:
                eur_mismatches += 1
                chf_mismatches += 1
            else:
                eur_sum = sum(float(row[9]) for row in components)
                chf_sum = sum(float(row[10]) for row in components)
                if contract_eur is None or abs(eur_sum - float(contract_eur)) > tolerance:
                    eur_mismatches += 1
                if contract_chf is None or abs(chf_sum - float(contract_chf)) > tolerance:
                    chf_mismatches += 1
        elif components:
            non_valued_with_components += 1

        for row in components:
            (
                valuation_date,
                delivery_month,
                market_id,
                quantity,
                fixed_price,
                forward_price,
                direction_sign,
                fx_date,
                fx_rate,
                value_eur,
                value_chf,
            ) = row
            if (
                not isinstance(quantity, (int, float))
                or not isinstance(fixed_price, (int, float))
                or not isinstance(forward_price, (int, float))
                or not isinstance(fx_rate, (int, float))
                or not isinstance(value_eur, (int, float))
                or not isinstance(value_chf, (int, float))
                or direction_sign not in (-1, 1)
                or quantity <= 0
                or fixed_price <= 0
                or forward_price <= 0
                or fx_rate <= 0
                or valuation_date != fx_date
            ):
                orphan_or_invalid += 1
            if valid_tolerance:
                expected_chf = float(value_eur) * float(fx_rate)
                if abs(float(value_chf) - expected_chf) > tolerance:
                    conversion_mismatches += 1

    controls.extend(
        [
            _run_control(
                run_id=run_id,
                check_name="VALUED_CONTRACT_DELIVERY_PRESENCE",
                dataset_name="VALUATION_RESULTS",
                passed=missing_valued == 0,
                expected_value="all valued contracts have delivery components",
                observed_value=f"{missing_valued} valued contract(s) missing components",
                checked_at=timestamp,
                failure_reason="A valued contract has no delivery component",
            ),
            _run_control(
                run_id=run_id,
                check_name="NON_VALUED_DELIVERY_ABSENCE",
                dataset_name="VALUATION_RESULTS",
                passed=non_valued_with_components == 0,
                expected_value="no components for excluded, unsupported or blocked contracts",
                observed_value=f"{non_valued_with_components} non-valued contract(s) with components",
                checked_at=timestamp,
                failure_reason="A non-valued contract contains delivery components",
            ),
            _run_control(
                run_id=run_id,
                check_name="CONTRACT_EUR_TOTAL_RECONCILIATION",
                dataset_name="VALUATION_RESULTS",
                passed=eur_mismatches == 0 and valid_tolerance,
                expected_value=f"component EUR sum = contract EUR total; tolerance={tolerance}",
                observed_value=f"{eur_mismatches} EUR mismatch(es)",
                checked_at=timestamp,
                failure_reason="EUR contract totals do not reconcile to EUR components",
            ),
            _run_control(
                run_id=run_id,
                check_name="CONTRACT_CHF_TOTAL_RECONCILIATION",
                dataset_name="VALUATION_RESULTS",
                passed=chf_mismatches == 0 and valid_tolerance,
                expected_value=f"component CHF sum = contract CHF total; tolerance={tolerance}",
                observed_value=f"{chf_mismatches} CHF mismatch(es)",
                checked_at=timestamp,
                failure_reason="CHF contract totals do not reconcile to CHF components",
            ),
            _run_control(
                run_id=run_id,
                check_name="EUR_CHF_COMPONENT_CONVERSION",
                dataset_name="VALUATION_RESULTS",
                passed=conversion_mismatches == 0 and valid_tolerance,
                expected_value=f"CHF component = EUR component × valuation-date FX; tolerance={tolerance}",
                observed_value=f"{conversion_mismatches} conversion mismatch(es)",
                checked_at=timestamp,
                failure_reason="Delivery CHF values do not reconcile to EUR values and FX",
            ),
            _run_control(
                run_id=run_id,
                check_name="DELIVERY_RESULT_SOURCE_INTEGRITY",
                dataset_name="VALUATION_RESULTS",
                passed=orphan_or_invalid == 0,
                expected_value="valid unique source-linked delivery components",
                observed_value=f"{orphan_or_invalid} invalid delivery component(s)",
                checked_at=timestamp,
                failure_reason="A delivery component has invalid quantities, rates or source fields",
            ),
        ]
    )

    for control in controls:
        _persist_control(connection, control)
    return controls


reconcile_valuation_results = verify_valuation_result_reconciliation


def verify_blocking_controls(
    connection: sqlite3.Connection,
    run_id: str,
    checked_at: datetime | None = None,
) -> list[ValuationControlRecord]:
    """Verify failed blocking controls have explicit persisted evidence."""
    timestamp = _checked_at(checked_at)
    blocking_failures = _result_count(
        connection,
        """
        SELECT COUNT(*)
        FROM validation_results
        WHERE run_id = ? AND severity = 'BLOCKING' AND status = 'FAIL'
        """,
        (run_id,),
    )
    summary = connection.execute(
        """
        SELECT coverage_status, blocked_contract_count
        FROM valuation_run_summary
        WHERE run_id = ?
        """,
        (run_id,),
    ).fetchone()
    coverage_status = summary[0] if summary is not None else None
    blocked_count = int(summary[1] or 0) if summary is not None else 0

    failed_required = coverage_status == "FAILED"
    passed = (
        (not failed_required and blocking_failures == 0)
        or (failed_required and blocking_failures > 0)
    )
    control = _run_control(
        run_id=run_id,
        check_name="BLOCKING_CONTROL_EVIDENCE",
        dataset_name="VALIDATION_RESULTS",
        passed=passed,
        expected_value=(
            "no blocking failures for non-FAILED coverage"
            if not failed_required
            else "at least one persisted blocking FAIL"
        ),
        observed_value=(
            f"coverage={coverage_status}; blocked={blocked_count}; "
            f"blocking_failures={blocking_failures}"
        ),
        checked_at=timestamp,
        failure_reason="Blocking control evidence does not match failed coverage",
    )
    _persist_control(connection, control)
    return [control]


def verify_coverage(
    connection: sqlite3.Connection,
    run_id: str,
    checked_at: datetime | None = None,
    tolerance: float = 1e-9,
) -> ValuationCoverageReport:
    """Verify all Stage 4.2D controls and return a coverage report."""
    timestamp = _checked_at(checked_at)
    summary = connection.execute(
        """
        SELECT
            coverage_status,
            selected_contract_count,
            valued_contract_count,
            excluded_contract_count,
            unsupported_contract_count,
            blocked_contract_count
        FROM valuation_run_summary
        WHERE run_id = ?
        """,
        (run_id,),
    ).fetchone()
    if summary is None:
        control = _run_control(
            run_id=run_id,
            check_name="COVERAGE_SUMMARY_EXISTS",
            dataset_name="COVERAGE",
            passed=False,
            expected_value="one valuation run summary",
            observed_value="missing",
            checked_at=timestamp,
            failure_reason="Valuation run summary is missing",
        )
        _persist_control(connection, control)
        return ValuationCoverageReport(
            run_id=run_id,
            coverage_status="FAILED",
            manifest_status="FAILED",
            reconciled=False,
            selected_contract_count=0,
            valued_contract_count=0,
            excluded_contract_count=0,
            unsupported_contract_count=0,
            blocked_contract_count=0,
            blocking_control_count=1,
            controls=(control,),
        )

    manifest = connection.execute(
        "SELECT run_status FROM run_manifest WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    manifest_status = str(manifest[0]) if manifest is not None else "MISSING"
    (
        coverage_status,
        selected,
        valued,
        excluded,
        unsupported,
        blocked,
    ) = (
        str(summary[0]),
        int(summary[1]),
        int(summary[2]),
        int(summary[3]),
        int(summary[4]),
        int(summary[5]),
    )

    controls: list[ValuationControlRecord] = []
    controls.extend(
        verify_contract_outcome_reconciliation(
            connection,
            run_id,
            selected,
            timestamp,
        )
    )
    controls.extend(
        verify_lifecycle_reconciliation(connection, run_id, timestamp)
    )
    controls.extend(
        verify_valuation_result_reconciliation(
            connection,
            run_id,
            tolerance,
            checked_at=timestamp,
        )
    )
    controls.extend(
        verify_blocking_controls(connection, run_id, timestamp)
    )

    coverage_control = _run_control(
        run_id=run_id,
        check_name="COVERAGE_VERIFICATION",
        dataset_name="COVERAGE",
        passed=(
            (
                coverage_status == "FULL"
                and unsupported == 0
                and blocked == 0
                and manifest_status == "SUCCESS"
            )
            or (
                coverage_status == "PARTIAL"
                and unsupported > 0
                and blocked == 0
                and manifest_status == "SUCCESS"
            )
            or (
                coverage_status == "FAILED"
                and manifest_status == "FAILED"
                and (
                    blocked > 0
                    or _result_count(
                        connection,
                        """
                        SELECT COUNT(*)
                        FROM validation_results
                        WHERE run_id = ? AND severity = 'BLOCKING' AND status = 'FAIL'
                        """,
                        (run_id,),
                    ) > 0
                )
            )
        ),
        expected_value="FULL/SUCCESS, PARTIAL/SUCCESS, or FAILED/FAILED",
        observed_value=f"coverage={coverage_status}; manifest={manifest_status}",
        checked_at=timestamp,
        failure_reason="Coverage and manifest lifecycle are inconsistent",
    )
    controls.append(coverage_control)
    _persist_control(connection, coverage_control)

    blocking_count = sum(
        1
        for control in controls
        if control["severity"] == "BLOCKING"
        and control["status"] == "FAIL"
    )
    persisted_blocking_count = _result_count(
        connection,
        """
        SELECT COUNT(*)
        FROM validation_results
        WHERE run_id = ? AND severity = 'BLOCKING' AND status = 'FAIL'
        """,
        (run_id,),
    )
    blocking_count = max(blocking_count, persisted_blocking_count)
    reconciled = blocking_count == 0 and coverage_status != "FAILED"

    return ValuationCoverageReport(
        run_id=run_id,
        coverage_status=coverage_status,
        manifest_status=manifest_status,
        reconciled=reconciled,
        selected_contract_count=selected,
        valued_contract_count=valued,
        excluded_contract_count=excluded,
        unsupported_contract_count=unsupported,
        blocked_contract_count=blocked,
        blocking_control_count=blocking_count,
        controls=tuple(controls),
    )


def verify_valuation_run(
    connection: sqlite3.Connection,
    run_id: str,
    tolerance: float = 1e-9,
    checked_at: datetime | None = None,
) -> ValuationCoverageReport:
    """Main Stage 4.2D valuation-run verification entry point."""
    return verify_coverage(connection, run_id, checked_at, tolerance)


verify_valuation_coverage = verify_coverage
