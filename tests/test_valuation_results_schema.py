import sqlite3
from pathlib import Path

import pytest

from commodity_analytics.storage import apply_schema


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATHS = [
    ROOT / "sql" / "sqlite" / "001_schema.sql",
    ROOT / "sql" / "sqlite" / "002_views.sql",
    ROOT / "sql" / "sqlite" / "003_stage3_schema.sql",
    ROOT / "sql" / "sqlite" / "004_valuation_foundation.sql",
    ROOT / "sql" / "sqlite" / "005_valuation_results.sql",
]


def create_database(path):
    apply_schema(path, SCHEMA_PATHS)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def seed_dimensions(connection):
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
        INSERT INTO delivery_months (
            delivery_month, delivery_year, delivery_month_number,
            delivery_start_date, delivery_end_date, calendar_days
        ) VALUES ('2026-01-01', 2026, 1, '2026-01-01', '2026-01-31', 31)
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
        INSERT INTO contracts (
            contract_id, portfolio_id, book_id, strategy, contract_type,
            contract_status, delivery_status, direction, market_id,
            counterparty_id, trade_date, delivery_start_month,
            delivery_end_month, nominal_period_quantity_mwh, quantity_unit,
            price_currency, price_unit, reporting_currency, maturity_bucket,
            risk_inclusion_flag, valuation_inclusion_flag, hedge_designation,
            hedge_relationship_id, termination_date
        ) VALUES (
            'TEST-CONTRACT-001', 'PORT-SYN-CHF-001',
            'BOOK-STRATEGIC-FORWARD', 'TEST', 'FIXED_PRICE_FORWARD',
            'OPEN', 'PRE_DELIVERY', 'BUY', 'APN', 'CP-UTL-01',
            '2025-12-01', '2026-01-01', '2026-01-01', 10.0, 'MWh',
            'EUR', 'EUR/MWh', 'CHF', '0-3_MONTHS', 1, 1, 'NONE',
            NULL, NULL
        )
        """
    )
    connection.execute(
        """
        INSERT INTO contract_delivery_periods (
            contract_id, delivery_month, quantity_mwh, period_status
        ) VALUES ('TEST-CONTRACT-001', '2026-01-01', 10.0, 'PLANNED')
        """
    )


def insert_manifest_and_run(connection, run_id="TEST-RUN-001"):
    connection.execute(
        """
        INSERT INTO run_manifest (
            run_id, stage, generator_version, configuration_version,
            started_at, completed_at, run_status
        ) VALUES (
            ?, '4.2', 'test-1.0', 'stage4-2.0',
            '2025-12-31T00:00:00', '2025-12-31T00:01:00', 'SUCCESS'
        )
        """,
        (run_id,),
    )
    connection.execute(
        """
        INSERT INTO valuation_runs (
            run_id, portfolio_id, valuation_date, reporting_currency,
            configuration_version
        ) VALUES (?, 'PORT-SYN-CHF-001', '2025-12-31', 'CHF', 'stage4-2.0')
        """,
        (run_id,),
    )


def insert_valued_contract_result(connection, run_id="TEST-RUN-001"):
    connection.execute(
        """
        INSERT INTO valuation_contract_results (
            run_id, contract_id, outcome_status, method_code, policy_version,
            reason, total_value_eur, total_value_chf
        ) VALUES (
            ?, 'TEST-CONTRACT-001', 'VALUED',
            'UNDISCOUNTED_FORWARD_MARK', 'stage4-2.0', NULL, 100.0, 95.0
        )
        """,
        (run_id,),
    )


def insert_delivery_result(connection, **overrides):
    values = {
        "run_id": "TEST-RUN-001",
        "contract_id": "TEST-CONTRACT-001",
        "valuation_date": "2025-12-31",
        "delivery_month": "2026-01-01",
        "market_id": "APN",
        "quantity_mwh": 10.0,
        "fixed_price_eur_mwh": 70.0,
        "forward_price_eur_mwh": 80.0,
        "direction_sign": 1,
        "fx_date": "2025-12-31",
        "fx_rate_chf_per_eur": 0.95,
        "value_eur": 100.0,
        "value_chf": 95.0,
    }
    values.update(overrides)
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    connection.execute(
        f"INSERT INTO valuation_delivery_results ({columns}) "
        f"VALUES ({placeholders})",
        tuple(values.values()),
    )


def insert_run_summary(connection, **overrides):
    values = {
        "run_id": "TEST-RUN-001",
        "coverage_status": "FULL",
        "policy_version": "stage4-2.0",
        "completed_at": "2025-12-31T00:01:00",
        "selected_contract_count": 1,
        "valued_contract_count": 1,
        "excluded_contract_count": 0,
        "unsupported_contract_count": 0,
        "blocked_contract_count": 0,
    }
    values.update(overrides)
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    connection.execute(
        f"INSERT INTO valuation_run_summary ({columns}) VALUES ({placeholders})",
        tuple(values.values()),
    )


def test_migration_creates_result_tables_view_and_replaces_manifest_trigger(
    tmp_path,
):
    connection = create_database(tmp_path / "valuation-results.sqlite")
    try:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {
            "valuation_run_summary",
            "valuation_contract_results",
            "valuation_delivery_results",
        } <= tables
        views = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'view'"
            )
        }
        assert "valuation_run_reconciliation" in views
        trigger_sql = connection.execute(
            """
            SELECT sql FROM sqlite_master
            WHERE type = 'trigger'
                AND name = 'trg_valuation_run_manifest_consistency'
            """
        ).fetchone()[0]
        assert "'4.2'" in trigger_sql
        assert "stage4-2.0" in trigger_sql
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_stage42_run_requires_matching_manifest_stage_and_configuration(tmp_path):
    connection = create_database(tmp_path / "valuation-manifest.sqlite")
    try:
        seed_dimensions(connection)
        connection.execute(
            """
            INSERT INTO run_manifest (
                run_id, stage, generator_version, configuration_version,
                started_at, run_status
            ) VALUES (
                'BAD-RUN', '4.1', 'test-1.0', 'stage4-1.0',
                '2025-12-31T00:00:00', 'RUNNING'
            )
            """
        )

        with pytest.raises(sqlite3.IntegrityError, match="Stage 4.2 run manifest"):
            connection.execute(
                """
                INSERT INTO valuation_runs (
                    run_id, portfolio_id, valuation_date, reporting_currency,
                    configuration_version
                ) VALUES (
                    'BAD-RUN', 'PORT-SYN-CHF-001', '2025-12-31',
                    'CHF', 'stage4-1.0'
                )
                """
            )

        insert_manifest_and_run(connection)
        assert connection.execute(
            "SELECT COUNT(*) FROM valuation_runs"
        ).fetchone()[0] == 1
    finally:
        connection.close()


@pytest.mark.parametrize(
    ("outcome", "method", "reason", "eur", "chf"),
    [
        ("VALUED", "UNDISCOUNTED_FORWARD_MARK", None, 100.0, 95.0),
        ("EXCLUDED", None, None, None, None),
        ("UNSUPPORTED", None, "Option model unsupported", None, None),
        ("BLOCKED", None, "Missing input", None, None),
    ],
)
def test_contract_outcomes_enforce_value_and_reason_shape(
    tmp_path, outcome, method, reason, eur, chf
):
    connection = create_database(tmp_path / f"outcome-{outcome}.sqlite")
    try:
        seed_dimensions(connection)
        insert_manifest_and_run(connection)
        if outcome != "VALUED":
            reason = reason or "Excluded by lifecycle policy"
        connection.execute(
            """
            INSERT INTO valuation_contract_results (
                run_id, contract_id, outcome_status, method_code, policy_version,
                reason, total_value_eur, total_value_chf
            ) VALUES (?, 'TEST-CONTRACT-001', ?, ?, 'stage4-2.0', ?, ?, ?)
            """,
            ("TEST-RUN-001", outcome, method, reason, eur, chf),
        )
        assert connection.execute(
            "SELECT outcome_status FROM valuation_contract_results"
        ).fetchone()[0] == outcome
    finally:
        connection.close()


def test_contract_results_reject_invalid_outcome_values_and_duplicate_keys(tmp_path):
    connection = create_database(tmp_path / "valuation-contract-checks.sqlite")
    try:
        seed_dimensions(connection)
        insert_manifest_and_run(connection)
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO valuation_contract_results (
                    run_id, contract_id, outcome_status, method_code,
                    policy_version, reason, total_value_eur, total_value_chf
                ) VALUES (
                    'TEST-RUN-001', 'TEST-CONTRACT-001', 'VALUED', NULL,
                    'stage4-2.0', NULL, NULL, NULL
                )
                """
            )
        connection.execute(
            """
            INSERT INTO valuation_contract_results (
                run_id, contract_id, outcome_status, method_code, policy_version,
                reason, total_value_eur, total_value_chf
            ) VALUES (
                'TEST-RUN-001', 'TEST-CONTRACT-001', 'UNSUPPORTED', NULL,
                'stage4-2.0', 'No supported method', NULL, NULL
            )
            """
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO valuation_contract_results (
                    run_id, contract_id, outcome_status, method_code,
                    policy_version, reason, total_value_eur, total_value_chf
                ) VALUES (
                    'TEST-RUN-001', 'TEST-CONTRACT-001', 'EXCLUDED', NULL,
                    'stage4-2.0', 'Already recorded', NULL, NULL
                )
                """
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO valuation_contract_results (
                    run_id, contract_id, outcome_status, method_code,
                    policy_version, reason, total_value_eur, total_value_chf
                ) VALUES (
                    'TEST-RUN-001', 'TEST-CONTRACT-001', 'EXCLUDED', NULL,
                    'stage4-2.0', ' ', NULL, NULL
                )
                """
            )
    finally:
        connection.close()


def test_delivery_results_require_valued_parent_and_valid_source_references(
    tmp_path,
):
    connection = create_database(tmp_path / "valuation-delivery-checks.sqlite")
    try:
        seed_dimensions(connection)
        insert_manifest_and_run(connection)
        connection.execute(
            """
            INSERT INTO valuation_contract_results (
                run_id, contract_id, outcome_status, method_code, policy_version,
                reason, total_value_eur, total_value_chf
            ) VALUES (
                'TEST-RUN-001', 'TEST-CONTRACT-001', 'UNSUPPORTED', NULL,
                'stage4-2.0', 'Unsupported type', NULL, NULL
            )
            """
        )
        with pytest.raises(
            sqlite3.IntegrityError, match="require a VALUED contract result"
        ):
            insert_delivery_result(connection)

        connection.execute("DELETE FROM valuation_contract_results")
        insert_valued_contract_result(connection)
        insert_delivery_result(connection)
        with pytest.raises(sqlite3.IntegrityError):
            insert_delivery_result(connection)
        with pytest.raises(sqlite3.IntegrityError):
            insert_delivery_result(
                connection,
                delivery_month="2026-02-01",
            )
        with pytest.raises(sqlite3.IntegrityError):
            insert_delivery_result(
                connection,
                valuation_date="2025-12-30",
            )
        with pytest.raises(
            sqlite3.IntegrityError, match="valuation-date CHF_PER_EUR rate"
        ):
            insert_delivery_result(
                connection,
                fx_date="2025-12-01",
            )
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


@pytest.mark.parametrize(
    ("overrides",),
    [
        ({"coverage_status": "UNKNOWN"},),
        ({"selected_contract_count": 2},),
        ({"policy_version": "other"},),
        ({"valued_contract_count": -1},),
        ({"coverage_status": "PARTIAL", "unsupported_contract_count": 0},),
        ({"coverage_status": "FULL", "unsupported_contract_count": 1,
          "selected_contract_count": 2},),
        ({"coverage_status": "FAILED", "blocked_contract_count": 0},),
    ],
)
def test_run_summary_enforces_coverage_counts_and_policy(tmp_path, overrides):
    connection = create_database(tmp_path / "valuation-summary-checks.sqlite")
    try:
        seed_dimensions(connection)
        insert_manifest_and_run(connection)
        with pytest.raises(sqlite3.IntegrityError):
            insert_run_summary(connection, **overrides)
    finally:
        connection.close()


def test_summary_coverage_must_match_manifest_lifecycle(tmp_path):
    connection = create_database(tmp_path / "valuation-summary-lifecycle.sqlite")
    try:
        seed_dimensions(connection)
        insert_manifest_and_run(connection)
        with pytest.raises(
            sqlite3.IntegrityError, match="Coverage status must agree"
        ):
            insert_run_summary(
                connection,
                coverage_status="FAILED",
                valued_contract_count=0,
                blocked_contract_count=1,
            )

        connection.execute(
            "UPDATE run_manifest SET run_status = 'FAILED' WHERE run_id = 'TEST-RUN-001'"
        )
        connection.execute(
            """
            INSERT INTO validation_results (
                validation_result_id, run_id, dataset_name, check_name, severity,
                status, exception_message, checked_at
            ) VALUES (
                'TEST-CONTROL-001', 'TEST-RUN-001', 'CONTRACTS',
                'TEST_BLOCKING_CONTROL', 'BLOCKING', 'FAIL',
                'Test blocking control', '2025-12-31T00:01:00'
            )
            """
        )
        connection.execute(
            """
            INSERT INTO valuation_contract_results (
                run_id, contract_id, outcome_status, method_code, policy_version,
                reason, total_value_eur, total_value_chf
            ) VALUES (
                'TEST-RUN-001', 'TEST-CONTRACT-001', 'BLOCKED', NULL,
                'stage4-2.0', 'Blocking issue', NULL, NULL
            )
            """
        )
        insert_run_summary(
            connection,
            coverage_status="FAILED",
            valued_contract_count=0,
            blocked_contract_count=1,
        )
        assert connection.execute(
            "SELECT coverage_status FROM valuation_run_summary"
        ).fetchone()[0] == "FAILED"
    finally:
        connection.close()


def test_run_reconciliation_view_checks_outcome_counts_and_delivery_presence(
    tmp_path,
):
    connection = create_database(tmp_path / "valuation-reconciliation.sqlite")
    try:
        seed_dimensions(connection)
        insert_manifest_and_run(connection)
        insert_valued_contract_result(connection)
        insert_delivery_result(connection)
        insert_run_summary(connection)

        row = connection.execute(
            """
            SELECT selected_contract_count, actual_selected_contract_count,
                   valued_contract_count, actual_valued_contract_count,
                   valued_contracts_without_delivery_results,
                   non_valued_contracts_with_delivery_results, is_reconciled
            FROM valuation_run_reconciliation
            WHERE run_id = 'TEST-RUN-001'
            """
        ).fetchone()
        assert row == (1, 1, 1, 1, 0, 0, 1)
    finally:
        connection.close()


def test_run_reconciliation_view_flags_mismatched_summary_counts(tmp_path):
    connection = create_database(tmp_path / "valuation-reconciliation-fail.sqlite")
    try:
        seed_dimensions(connection)
        insert_manifest_and_run(connection)
        insert_valued_contract_result(connection)
        insert_delivery_result(connection)
        insert_run_summary(
            connection,
            selected_contract_count=2,
            valued_contract_count=2,
        )

        row = connection.execute(
            """
            SELECT actual_selected_contract_count,
                   actual_valued_contract_count, is_reconciled
            FROM valuation_run_reconciliation
            WHERE run_id = 'TEST-RUN-001'
            """
        ).fetchone()
        assert row == (1, 1, 0)
    finally:
        connection.close()
