from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path
import sqlite3

import pytest

from commodity_analytics.stage3_config import load_stage3_config
from commodity_analytics.stage4_config import load_stage4_config
from commodity_analytics.storage import apply_schema
from commodity_analytics.valuation_controls import (
    REQUIRED_VALUATION_INPUTS,
    reconcile_valuation_input_counts,
    verify_contract_outcome_reconciliation,
    verify_lifecycle_reconciliation,
    verify_valuation_result_reconciliation,
    verify_blocking_controls,
    verify_valuation_run,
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


SCHEMA_PATHS = [
    ROOT / "sql" / "sqlite" / "001_schema.sql",
    ROOT / "sql" / "sqlite" / "002_views.sql",
    ROOT / "sql" / "sqlite" / "003_stage3_schema.sql",
    ROOT / "sql" / "sqlite" / "004_valuation_foundation.sql",
    ROOT / "sql" / "sqlite" / "005_valuation_results.sql",
]


def create_valuation_database(path):
    apply_schema(path, SCHEMA_PATHS)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute(
        """
        INSERT INTO calendar (
            calendar_date, year, month, day, day_of_week, is_weekday,
            is_business_day, calendar_version
        ) VALUES
            ('2025-12-01', 2025, 12, 1, 1, 1, 1, 'test'),
            ('2025-12-31', 2025, 12, 31, 3, 1, 1, 'test')
        """
    )
    connection.execute(
        """
        INSERT INTO markets (
            market_id, commodity, market_name, price_currency, price_unit,
            is_synthetic
        ) VALUES ('APN', 'POWER', 'Alpine Power North', 'EUR', 'EUR/MWh', 1)
        """
    )
    connection.execute(
        """
        INSERT INTO delivery_months (
            delivery_month, delivery_year, delivery_month_number,
            delivery_start_date, delivery_end_date, calendar_days
        ) VALUES ('2026-01-01', 2026, 1, '2026-01-01', '2026-01-31', 31)
        """
    )
    connection.execute(
        """
        INSERT INTO fx_rates (
            fx_date, currency_pair, quote_convention, rate_chf_per_eur,
            rate_type, generator_version, seed_id
        ) VALUES (
            '2025-12-31', 'EUR/CHF', 'CHF_PER_EUR', 0.95,
            'TEST', 'test-1.0', 260401
        )
        """
    )
    connection.execute(
        """
        INSERT INTO forward_curves (
            valuation_date, market_id, delivery_month, forward_price_eur_mwh,
            curve_rank, curve_method, generator_version, seed_id
        ) VALUES (
            '2025-12-31', 'APN', '2026-01-01', 80.0,
            1, 'TEST', 'test-1.0', 260403
        )
        """
    )
    connection.execute(
        """
        INSERT INTO run_manifest (
            run_id, stage, generator_version, configuration_version,
            started_at, completed_at, run_status
        ) VALUES (
            'STAGE42D-RUN', '4.2', 'test-1.0', 'stage4-2.0',
            '2025-12-31T00:00:00', '2025-12-31T00:01:00', 'SUCCESS'
        )
        """
    )
    connection.execute(
        """
        INSERT INTO valuation_runs (
            run_id, portfolio_id, valuation_date, reporting_currency,
            configuration_version
        ) VALUES (
            'STAGE42D-RUN', 'PORT-SYN-CHF-001', '2025-12-31',
            'CHF', 'stage4-2.0'
        )
        """
    )
    return connection


def insert_contract_result(
    connection,
    contract_id,
    outcome_status,
    total_eur=None,
    total_chf=None,
):
    method = "UNDISCOUNTED_FORWARD_MARK" if outcome_status == "VALUED" else None
    reason = None if outcome_status == "VALUED" else f"{outcome_status} for test"
    connection.execute(
        """
        INSERT OR IGNORE INTO contracts (
            contract_id, portfolio_id, book_id, strategy, contract_type,
            contract_status, delivery_status, direction, market_id,
            counterparty_id, trade_date, delivery_start_month,
            delivery_end_month, nominal_period_quantity_mwh, quantity_unit,
            price_currency, price_unit, reporting_currency, maturity_bucket,
            risk_inclusion_flag, valuation_inclusion_flag, hedge_designation,
            hedge_relationship_id, termination_date
        ) VALUES (
            ?, 'PORT-SYN-CHF-001', 'BOOK-STRATEGIC-FORWARD', 'TEST',
            'FIXED_PRICE_FORWARD', 'OPEN', 'PRE_DELIVERY', 'BUY', 'APN',
            'CP-UTL-01', '2025-12-01', '2026-01-01', '2026-01-01', 10.0,
            'MWh', 'EUR', 'EUR/MWh', 'CHF', '0-3_MONTHS', 1, 1, 'NONE',
            NULL, NULL
        )
        """,
        (contract_id,),
    )
    connection.execute(
        """
        INSERT OR IGNORE INTO fixed_forward_terms (
            contract_id, fixed_price_eur_mwh
        ) VALUES (?, 70.0)
        """,
        (contract_id,),
    )
    connection.execute(
        """
        INSERT OR IGNORE INTO contract_delivery_periods (
            contract_id, delivery_month, quantity_mwh, period_status
        ) VALUES (?, '2026-01-01', 10.0, 'PLANNED')
        """,
        (contract_id,),
    )
    connection.execute(
        """
        INSERT INTO valuation_contract_results (
            run_id, contract_id, outcome_status, method_code, policy_version,
            reason, total_value_eur, total_value_chf
        ) VALUES (
            'STAGE42D-RUN', ?, ?, ?, 'stage4-2.0', ?, ?, ?
        )
        """,
        (contract_id, outcome_status, method, reason, total_eur, total_chf),
    )


def insert_summary(
    connection,
    *,
    coverage_status="FULL",
    selected=1,
    valued=1,
    excluded=0,
    unsupported=0,
    blocked=0,
):
    connection.execute(
        """
        INSERT INTO valuation_run_summary (
            run_id, coverage_status, policy_version, completed_at,
            selected_contract_count, valued_contract_count,
            excluded_contract_count, unsupported_contract_count,
            blocked_contract_count
        ) VALUES (
            'STAGE42D-RUN', ?, 'stage4-2.0', '2025-12-31T00:01:00',
            ?, ?, ?, ?, ?
        )
        """,
        (
            coverage_status,
            selected,
            valued,
            excluded,
            unsupported,
            blocked,
        ),
    )


def test_contract_outcome_reconciliation_passes_and_detects_mismatch(tmp_path):
    connection = create_valuation_database(tmp_path / "outcome-reconciliation.sqlite")
    try:
        insert_contract_result(connection, "CONTRACT-1", "VALUED", 100.0, 95.0)
        insert_summary(connection)

        controls = verify_contract_outcome_reconciliation(
            connection,
            "STAGE42D-RUN",
            1,
            CHECKED_AT,
        )
        assert all(control["status"] == "PASS" for control in controls)

        insert_contract_result(connection, "CONTRACT-2", "EXCLUDED")
        mismatches = verify_contract_outcome_reconciliation(
            connection,
            "STAGE42D-RUN",
            1,
            CHECKED_AT,
        )
        population = next(
            control
            for control in mismatches
            if control["check_name"] == "CONTRACT_RESULT_POPULATION"
        )
        assert population["status"] == "FAIL"
        assert population["severity"] == "BLOCKING"
    finally:
        connection.close()


def test_lifecycle_reconciliation_accepts_full_and_rejects_partial_mismatch(tmp_path):
    connection = create_valuation_database(tmp_path / "lifecycle-reconciliation.sqlite")
    try:
        insert_contract_result(connection, "CONTRACT-1", "VALUED", 100.0, 95.0)
        insert_summary(connection)

        controls = verify_lifecycle_reconciliation(
            connection,
            "STAGE42D-RUN",
            CHECKED_AT,
        )
        assert all(control["status"] == "PASS" for control in controls)

        connection.execute(
            """
            UPDATE valuation_run_summary
            SET coverage_status = 'PARTIAL',
                valued_contract_count = 0,
                unsupported_contract_count = 1
            """
        )
        partial_controls = verify_lifecycle_reconciliation(
            connection,
            "STAGE42D-RUN",
            CHECKED_AT,
        )
        partial = next(
            control
            for control in partial_controls
            if control["check_name"] == "PARTIAL_COVERAGE_OUTCOME"
        )
        assert partial["status"] == "PASS"
    finally:
        connection.close()


def test_delivery_reconciliation_detects_missing_and_mismatched_totals(tmp_path):
    connection = create_valuation_database(tmp_path / "delivery-reconciliation.sqlite")
    try:
        insert_contract_result(connection, "CONTRACT-1", "VALUED", 100.0, 95.0)
        insert_summary(connection)

        missing = verify_valuation_result_reconciliation(
            connection,
            "STAGE42D-RUN",
            1e-9,
            CHECKED_AT,
        )
        presence = next(
            control
            for control in missing
            if control["check_name"] == "VALUED_CONTRACT_DELIVERY_PRESENCE"
        )
        assert presence["status"] == "FAIL"

        connection.execute(
            """
            INSERT INTO valuation_delivery_results (
                run_id, contract_id, valuation_date, delivery_month, market_id,
                quantity_mwh, fixed_price_eur_mwh, forward_price_eur_mwh,
                direction_sign, fx_date, fx_rate_chf_per_eur,
                value_eur, value_chf
            ) VALUES (
                'STAGE42D-RUN', 'CONTRACT-1', '2025-12-31', '2026-01-01',
                'APN', 10.0, 70.0, 80.0, 1, '2025-12-31', 0.95,
                100.0, 95.0
            )
            """
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO valuation_contract_results (
                    run_id, contract_id, outcome_status, method_code, policy_version,
                    reason, total_value_eur, total_value_chf
                ) VALUES (
                    'STAGE42D-RUN', 'CONTRACT-MISSING', 'UNSUPPORTED', NULL,
                    'stage4-2.0', 'Unsupported', NULL, NULL
                )
                """
            )
    finally:
        connection.close()


def test_delivery_reconciliation_passes_source_and_amounts(tmp_path):
    connection = create_valuation_database(tmp_path / "delivery-pass.sqlite")
    try:
        insert_contract_result(connection, "CONTRACT-1", "VALUED", 100.0, 95.0)
        insert_summary(connection)
        connection.execute(
            """
            INSERT INTO valuation_delivery_results (
                run_id, contract_id, valuation_date, delivery_month, market_id,
                quantity_mwh, fixed_price_eur_mwh, forward_price_eur_mwh,
                direction_sign, fx_date, fx_rate_chf_per_eur,
                value_eur, value_chf
            ) VALUES (
                'STAGE42D-RUN', 'CONTRACT-1', '2025-12-31', '2026-01-01',
                'APN', 10.0, 70.0, 80.0, 1, '2025-12-31', 0.95,
                100.0, 95.0
            )
            """
        )
        controls = verify_valuation_result_reconciliation(
            connection,
            "STAGE42D-RUN",
            1e-9,
            CHECKED_AT,
        )
        assert all(control["status"] == "PASS" for control in controls)
    finally:
        connection.close()


def test_blocking_control_verification_requires_failed_evidence(tmp_path):
    connection = create_valuation_database(tmp_path / "blocking-evidence.sqlite")
    try:
        insert_contract_result(connection, "CONTRACT-1", "BLOCKED")
        insert_summary(
            connection,
            coverage_status="FULL",
            selected=1,
            valued=1,
            blocked=0,
        )
        connection.execute(
            "UPDATE run_manifest SET run_status = 'FAILED' WHERE run_id = 'STAGE42D-RUN'"
        )
        connection.execute(
            """
            UPDATE valuation_run_summary
            SET coverage_status = 'FAILED',
                valued_contract_count = 0,
                blocked_contract_count = 1
            """
        )

        before = verify_blocking_controls(
            connection,
            "STAGE42D-RUN",
            CHECKED_AT,
        )
        assert before[0]["status"] == "FAIL"

        connection.execute(
            """
            INSERT INTO validation_results (
                validation_result_id, run_id, dataset_name, check_name,
                severity, expected_value, observed_value, status,
                exception_message, checked_at
            ) VALUES (
                'STAGE42D-BLOCK', 'STAGE42D-RUN', 'CONTRACTS',
                'MISSING_INPUT', 'BLOCKING', 'valid input', 'missing',
                'FAIL', 'Missing input', '2025-12-31T00:01:00'
            )
            """
        )
        after = verify_blocking_controls(
            connection,
            "STAGE42D-RUN",
            CHECKED_AT,
        )
        assert after[0]["status"] == "PASS"
    finally:
        connection.close()


def test_full_partial_and_failed_coverage_reporting(tmp_path):
    connection = create_valuation_database(tmp_path / "coverage-report.sqlite")
    try:
        insert_contract_result(connection, "CONTRACT-1", "VALUED", 100.0, 95.0)
        insert_summary(connection)
        connection.execute(
            """
            INSERT INTO valuation_delivery_results (
                run_id, contract_id, valuation_date, delivery_month, market_id,
                quantity_mwh, fixed_price_eur_mwh, forward_price_eur_mwh,
                direction_sign, fx_date, fx_rate_chf_per_eur,
                value_eur, value_chf
            ) VALUES (
                'STAGE42D-RUN', 'CONTRACT-1', '2025-12-31', '2026-01-01',
                'APN', 10.0, 70.0, 80.0, 1, '2025-12-31', 0.95,
                100.0, 95.0
            )
            """
        )

        report = verify_valuation_run(
            connection,
            "STAGE42D-RUN",
            1e-9,
            CHECKED_AT,
        )
        assert report.coverage_status == "FULL"
        assert report.manifest_status == "SUCCESS"
        assert report.reconciled is True
        assert report.blocking_control_count == 0

        connection.execute("DELETE FROM valuation_delivery_results")
        connection.execute("DELETE FROM valuation_contract_results")
        insert_contract_result(connection, "CONTRACT-1", "UNSUPPORTED")
        connection.execute(
            """
            UPDATE valuation_run_summary
            SET coverage_status = 'PARTIAL',
                valued_contract_count = 0,
                unsupported_contract_count = 1
            """
        )
        partial_report = verify_valuation_run(
            connection,
            "STAGE42D-RUN",
            1e-9,
            CHECKED_AT,
        )
        assert partial_report.coverage_status == "PARTIAL"
        assert partial_report.reconciled is True

        connection.execute("DELETE FROM valuation_contract_results")
        insert_contract_result(connection, "CONTRACT-1", "BLOCKED")
        connection.execute(
            "UPDATE run_manifest SET run_status = 'FAILED' WHERE run_id = 'STAGE42D-RUN'"
        )
        connection.execute(
            """
            INSERT INTO validation_results (
                validation_result_id, run_id, dataset_name, check_name,
                severity, expected_value, observed_value, status,
                exception_message, checked_at
            ) VALUES (
                'STAGE42D-BLOCK-FAILED', 'STAGE42D-RUN', 'CONTRACTS',
                'MISSING_INPUT', 'BLOCKING', 'valid input', 'missing',
                'FAIL', 'Missing input', '2025-12-31T00:01:00'
            )
            """
        )
        connection.execute(
            """
            UPDATE valuation_run_summary
            SET coverage_status = 'FAILED',
                valued_contract_count = 0,
                unsupported_contract_count = 0,
                blocked_contract_count = 1
            """
        )
        failed_report = verify_valuation_run(
            connection,
            "STAGE42D-RUN",
            1e-9,
            CHECKED_AT,
        )
        assert failed_report.coverage_status == "FAILED"
        assert failed_report.manifest_status == "FAILED"
        assert failed_report.reconciled is False
        assert failed_report.blocking_control_count >= 1
    finally:
        connection.close()
