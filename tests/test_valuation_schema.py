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
]


def create_database(path):
    apply_schema(path, SCHEMA_PATHS)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def insert_run_manifest(
    connection,
    run_id="TEST-RUN-001",
    stage="4.1",
    configuration_version="stage4-1.0",
):
    connection.execute(
        """
        INSERT INTO run_manifest (
            run_id, stage, generator_version, configuration_version,
            started_at, run_status
        ) VALUES (?, ?, 'test-1.0', ?, '2025-12-31T00:00:00', 'RUNNING')
        """,
        (run_id, stage, configuration_version),
    )


def insert_valuation_run(connection, run_id="TEST-RUN-001", **overrides):
    values = {
        "run_id": run_id,
        "portfolio_id": "PORT-SYN-CHF-001",
        "valuation_date": "2025-12-31",
        "reporting_currency": "CHF",
        "configuration_version": "stage4-1.0",
    }
    values.update(overrides)
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    connection.execute(
        f"INSERT INTO valuation_runs ({columns}) VALUES ({placeholders})",
        tuple(values.values()),
    )


def insert_run_input(connection, **overrides):
    values = {
        "run_id": "TEST-RUN-001",
        "dataset_name": "FORWARD_CURVES",
        "as_of_date": "2025-12-31",
        "source_version": "synthetic-1.0",
        "seed_id": 260403,
        "record_count": 96,
        "content_fingerprint": "sha256:test-fingerprint",
    }
    values.update(overrides)
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    connection.execute(
        f"INSERT INTO valuation_run_inputs ({columns}) VALUES ({placeholders})",
        tuple(values.values()),
    )


def add_valuation_date(connection):
    connection.execute(
        """
        INSERT INTO calendar (
            calendar_date, year, month, day, day_of_week, is_weekday,
            is_business_day, calendar_version
        ) VALUES ('2025-12-31', 2025, 12, 31, 3, 1, 1, 'test')
        """
    )


def test_migration_creates_only_run_and_input_provenance_structures(tmp_path):
    connection = create_database(tmp_path / "valuation-foundation.sqlite")
    try:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {"valuation_runs", "valuation_run_inputs"} <= tables
        valuation_tables = {
            table_name
            for table_name in tables
            if table_name.startswith("valuation_")
        }
        assert valuation_tables == {"valuation_runs", "valuation_run_inputs"}
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_run_and_input_provenance_persist_with_foreign_keys_and_metadata(tmp_path):
    connection = create_database(tmp_path / "valuation-inputs.sqlite")
    try:
        add_valuation_date(connection)
        insert_run_manifest(connection)
        insert_valuation_run(connection)
        insert_run_input(connection)

        assert connection.execute(
            """
            SELECT run_id, portfolio_id, valuation_date, reporting_currency,
                   configuration_version
            FROM valuation_runs
            """
        ).fetchone() == (
            "TEST-RUN-001",
            "PORT-SYN-CHF-001",
            "2025-12-31",
            "CHF",
            "stage4-1.0",
        )
        assert connection.execute(
            """
            SELECT dataset_name, as_of_date, source_version, seed_id,
                   record_count, content_fingerprint
            FROM valuation_run_inputs
            """
        ).fetchone() == (
            "FORWARD_CURVES",
            "2025-12-31",
            "synthetic-1.0",
            260403,
            96,
            "sha256:test-fingerprint",
        )
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_runs_require_manifest_portfolio_and_valid_valuation_date(tmp_path):
    connection = create_database(tmp_path / "valuation-run-fk.sqlite")
    try:
        add_valuation_date(connection)
        with pytest.raises(sqlite3.IntegrityError):
            insert_valuation_run(connection)

        insert_run_manifest(connection, stage="3.1")
        with pytest.raises(
            sqlite3.IntegrityError, match="Stage 4.1 run manifest"
        ):
            insert_valuation_run(connection)

        connection.execute("DELETE FROM run_manifest")
        insert_run_manifest(connection)
        with pytest.raises(sqlite3.IntegrityError):
            insert_valuation_run(connection, portfolio_id="UNKNOWN-PORTFOLIO")
        with pytest.raises(sqlite3.IntegrityError):
            insert_valuation_run(connection, valuation_date="2025-12-30")
        with pytest.raises(sqlite3.IntegrityError):
            insert_valuation_run(connection, configuration_version="other-version")

        insert_valuation_run(connection)
        with pytest.raises(sqlite3.IntegrityError):
            insert_valuation_run(connection, configuration_version=" ")
        with pytest.raises(sqlite3.IntegrityError):
            insert_valuation_run(connection, reporting_currency="EUR")
    finally:
        connection.close()


def test_inputs_enforce_dataset_keys_run_reference_and_provenance_constraints(
    tmp_path,
):
    connection = create_database(tmp_path / "valuation-input-checks.sqlite")
    try:
        add_valuation_date(connection)
        insert_run_manifest(connection)
        insert_valuation_run(connection)

        with pytest.raises(sqlite3.IntegrityError):
            insert_run_input(connection, run_id="UNKNOWN-RUN")
        with pytest.raises(sqlite3.IntegrityError):
            insert_run_input(connection, dataset_name="UNKNOWN_DATASET")
        with pytest.raises(sqlite3.IntegrityError):
            insert_run_input(connection, source_version=" ")
        with pytest.raises(sqlite3.IntegrityError):
            insert_run_input(connection, seed_id=-1)
        with pytest.raises(sqlite3.IntegrityError):
            insert_run_input(connection, record_count=-1)
        with pytest.raises(sqlite3.IntegrityError):
            insert_run_input(connection, content_fingerprint=" ")
        with pytest.raises(sqlite3.IntegrityError):
            insert_run_input(connection, as_of_date="2025-12-30")

        insert_run_input(connection)
        with pytest.raises(sqlite3.IntegrityError):
            insert_run_input(connection)

        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
