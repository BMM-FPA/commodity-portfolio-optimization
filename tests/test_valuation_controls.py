from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from commodity_analytics.stage3_config import load_stage3_config
from commodity_analytics.stage4_config import load_stage4_config
from commodity_analytics.valuation_controls import (
    REQUIRED_VALUATION_INPUTS,
    reconcile_valuation_input_counts,
    validate_valuation_preflight,
)
from commodity_analytics.valuation_models import (
    ValuationInputProvenance,
    ValuationRunMetadata,
)


ROOT = Path(__file__).resolve().parents[1]
CHECKED_AT = datetime(2025, 12, 31, tzinfo=timezone.utc)


@pytest.fixture
def configs():
    return (
        load_stage4_config(
            ROOT / "config" / "stage4.toml",
            ROOT / "config" / "stage3.toml",
            ROOT / "config" / "seeds.toml",
        ),
        load_stage3_config(
            ROOT / "config" / "stage3.toml",
            ROOT / "config" / "seeds.toml",
        ),
    )


@pytest.fixture
def run_metadata() -> ValuationRunMetadata:
    return {
        "run_id": "TEST-RUN-001",
        "stage": "4.1",
        "configuration_version": "stage4-1.0",
        "valuation_date": date(2025, 12, 31),
        "portfolio_id": "PORT-SYN-CHF-001",
        "reporting_currency": "CHF",
        "run_status": "RUNNING",
    }


@pytest.fixture
def complete_provenance() -> list[ValuationInputProvenance]:
    return [
        {
            "run_id": "TEST-RUN-001",
            "dataset_name": dataset,
            "as_of_date": date(2025, 12, 31),
            "source_version": f"synthetic-{dataset.lower()}-1.0",
            "seed_id": None,
            "record_count": count,
            "content_fingerprint": None,
        }
        for dataset, count in zip(
            REQUIRED_VALUATION_INPUTS, (1000, 96, 4, 1), strict=True
        )
    ]


def _controls(configs, run_metadata, provenance):
    stage4_config, stage3_config = configs
    return validate_valuation_preflight(
        stage4_config,
        stage3_config,
        run_metadata,
        provenance,
        CHECKED_AT,
    )


def test_preflight_passes_for_consistent_configuration_and_complete_inputs(
    configs, run_metadata, complete_provenance
):
    controls = _controls(configs, run_metadata, complete_provenance)

    assert controls
    assert all(control["severity"] == "BLOCKING" for control in controls)
    assert all(control["status"] == "PASS" for control in controls)
    assert all(control["checked_at"] == CHECKED_AT for control in controls)


@pytest.mark.parametrize(
    ("name", "stage4_changes", "stage3_changes", "run_changes"),
    [
        (
            "STAGE_CONFIGURATION",
            {"configuration_version": "other-version"},
            {},
            {},
        ),
        ("PORTFOLIO_IDENTITY", {}, {}, {"portfolio_id": "OTHER-PORTFOLIO"}),
        (
            "VALUATION_DATE",
            {},
            {},
            {"valuation_date": date(2025, 12, 30)},
        ),
        (
            "CURRENCY_AND_UNIT_CONVENTIONS",
            {"energy_unit": "GWh"},
            {},
            {},
        ),
        (
            "CURRENCY_AND_UNIT_CONVENTIONS",
            {},
            {},
            {"reporting_currency": "EUR"},
        ),
    ],
)
def test_preflight_emits_explicit_blocking_outcome_on_config_mismatch(
    configs,
    run_metadata,
    complete_provenance,
    name,
    stage4_changes,
    stage3_changes,
    run_changes,
):
    stage4_config, stage3_config = configs
    stage4_config = replace(stage4_config, **stage4_changes)
    stage3_config = replace(stage3_config, **stage3_changes)
    run_metadata = {**run_metadata, **run_changes}

    controls = validate_valuation_preflight(
        stage4_config, stage3_config, run_metadata, complete_provenance, CHECKED_AT
    )
    matching = [control for control in controls if control["check_name"] == name]

    assert len(matching) == 1
    assert matching[0]["severity"] == "BLOCKING"
    assert matching[0]["status"] == "FAIL"
    assert matching[0]["exception_message"]


@pytest.mark.parametrize("missing_dataset", REQUIRED_VALUATION_INPUTS)
def test_preflight_blocks_missing_required_input(
    configs, run_metadata, complete_provenance, missing_dataset
):
    provenance = [
        record
        for record in complete_provenance
        if record["dataset_name"] != missing_dataset
    ]

    controls = _controls(configs, run_metadata, provenance)
    missing = [
        control
        for control in controls
        if control["check_name"] == "REQUIRED_INPUT_PRESENCE"
        and control["dataset_name"] == missing_dataset
    ]

    assert len(missing) == 1
    assert missing[0]["severity"] == "BLOCKING"
    assert missing[0]["status"] == "FAIL"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("run_id", "ANOTHER-RUN"),
        ("as_of_date", None),
        ("source_version", ""),
        ("record_count", 0),
        ("seed_id", -1),
        ("content_fingerprint", ""),
    ],
)
def test_preflight_blocks_incomplete_or_inconsistent_provenance(
    configs, run_metadata, complete_provenance, field, value
):
    broken = list(complete_provenance)
    broken[0] = {**broken[0], field: value}

    controls = _controls(configs, run_metadata, broken)
    provenance_control = next(
        control
        for control in controls
        if control["check_name"] == "INPUT_PROVENANCE_COMPLETENESS"
        and control["dataset_name"] == "CONTRACTS"
    )

    assert provenance_control["severity"] == "BLOCKING"
    assert provenance_control["status"] == "FAIL"
    assert provenance_control["exception_message"]


def test_preflight_blocks_duplicate_provenance_records(
    configs, run_metadata, complete_provenance
):
    provenance = [*complete_provenance, complete_provenance[0]]

    controls = _controls(configs, run_metadata, provenance)
    contract_presence = next(
        control
        for control in controls
        if control["check_name"] == "REQUIRED_INPUT_PRESENCE"
        and control["dataset_name"] == "CONTRACTS"
    )

    assert contract_presence["status"] == "FAIL"
    assert contract_presence["severity"] == "BLOCKING"


def test_preflight_blocks_missing_run_identity(configs, run_metadata, complete_provenance):
    run_metadata = {**run_metadata, "run_id": ""}

    controls = _controls(configs, run_metadata, complete_provenance)
    run_identity = next(control for control in controls if control["check_name"] == "RUN_IDENTITY")

    assert run_identity["severity"] == "BLOCKING"
    assert run_identity["status"] == "FAIL"


def test_input_count_reconciliation_reports_pass_and_blocking_mismatch(
    complete_provenance,
):
    expected_counts = {
        "CONTRACTS": 1000,
        "FORWARD_CURVES": 96,
        "SPOT_SETTLEMENT": 4,
        "FX_RATES": 2,
    }

    controls = reconcile_valuation_input_counts(
        complete_provenance,
        expected_counts,
        "TEST-RUN-001",
        CHECKED_AT,
    )

    assert [control["dataset_name"] for control in controls] == list(
        REQUIRED_VALUATION_INPUTS
    )
    assert all(control["severity"] == "BLOCKING" for control in controls)
    assert [control["status"] for control in controls] == [
        "PASS",
        "PASS",
        "PASS",
        "FAIL",
    ]
    assert controls[-1]["exception_message"]


def test_count_reconciliation_rejects_provenance_for_another_run(
    complete_provenance,
):
    controls = reconcile_valuation_input_counts(
        complete_provenance,
        {
            "CONTRACTS": 1000,
            "FORWARD_CURVES": 96,
            "SPOT_SETTLEMENT": 4,
            "FX_RATES": 1,
        },
        "DIFFERENT-RUN",
        CHECKED_AT,
    )

    assert all(control["status"] == "FAIL" for control in controls)
    assert all(control["severity"] == "BLOCKING" for control in controls)


def test_count_reconciliation_blocks_missing_or_invalid_expected_counts(
    complete_provenance,
):
    controls = reconcile_valuation_input_counts(
        complete_provenance,
        {"CONTRACTS": True, "FORWARD_CURVES": -1},
        "TEST-RUN-001",
        CHECKED_AT,
    )

    assert len(controls) == len(REQUIRED_VALUATION_INPUTS)
    assert all(control["severity"] == "BLOCKING" for control in controls)
    assert all(control["status"] == "FAIL" for control in controls)
