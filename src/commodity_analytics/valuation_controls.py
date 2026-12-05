"""Preflight and input-count reconciliation controls for Stage 4.1."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Final

from commodity_analytics.stage3_config import Stage3Config
from commodity_analytics.stage4_config import Stage4Config
from commodity_analytics.valuation_models import (
    ValuationControlRecord,
    ValuationInputProvenance,
    ValuationRunMetadata,
)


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
