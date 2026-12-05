import sqlite3
from pathlib import Path

import pytest

from commodity_analytics.storage import apply_schema


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATHS = [
    ROOT / "sql" / "sqlite" / f"{index:03d}_{name}.sql"
    for index, name in (
        (1, "schema"),
        (2, "views"),
        (3, "stage3_schema"),
        (4, "valuation_foundation"),
        (5, "valuation_results"),
        (6, "exposure_foundation"),
        (7, "historical_pnl_replay"),
    )
]


def create_database(path):
    apply_schema(path, SCHEMA_PATHS)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def seed_run(connection):
    connection.execute(
        """
        INSERT INTO calendar (
            calendar_date, year, month, day, day_of_week, is_weekday,
            is_business_day, calendar_version
        ) VALUES
            ('2025-12-30', 2025, 12, 30, 2, 1, 1, 'test'),
            ('2025-12-31', 2025, 12, 31, 3, 1, 1, 'test')
        """
    )
    connection.execute(
        """
        INSERT INTO run_manifest (
            run_id, stage, generator_version, configuration_version,
            started_at, completed_at, run_status
        ) VALUES (
            'TEST-RUN', '4.2', 'test-1.0', 'stage4-2.0',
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
            'TEST-RUN', 'PORT-SYN-CHF-001', '2025-12-31', 'CHF', 'stage4-2.0'
        )
        """
    )


def test_migration_creates_stage5b_tables_view_and_valid_foreign_keys(tmp_path):
    connection = create_database(tmp_path / "pnl-schema.sqlite")
    try:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {
            "pnl_run_summary",
            "pnl_run_inputs",
            "pnl_scenarios",
            "contract_pnl_results",
            "pnl_aggregations",
            "pnl_control_results",
        } <= tables
        views = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'view'"
            )
        }
        assert "pnl_run_reconciliation" in views
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_input_provenance_requires_known_dataset_and_existing_run(tmp_path):
    connection = create_database(tmp_path / "pnl-inputs.sqlite")
    try:
        seed_run(connection)
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO pnl_run_inputs (
                    run_id, dataset_name, start_date, end_date, source_version,
                    record_count, content_fingerprint
                ) VALUES (
                    'TEST-RUN', 'UNKNOWN', '2025-12-30', '2025-12-31',
                    'test', 1, 'abc'
                )
                """
            )
        connection.execute(
            """
            INSERT INTO pnl_run_inputs (
                run_id, dataset_name, start_date, end_date, source_version,
                seed_id, record_count, content_fingerprint
            ) VALUES (
                'TEST-RUN', 'HISTORICAL_FX_RATES', '2025-12-30',
                '2025-12-31', 'test-1.0', 260401, 2, 'abc'
            )
            """
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO pnl_run_inputs (
                    run_id, dataset_name, start_date, end_date, source_version,
                    record_count, content_fingerprint
                ) VALUES (
                    'MISSING-RUN', 'HISTORICAL_FX_RATES', '2025-12-30',
                    '2025-12-31', 'test-1.0', 2, 'abc'
                )
                """
            )
    finally:
        connection.close()
