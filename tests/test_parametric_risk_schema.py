import sqlite3
from pathlib import Path

import pytest

from commodity_analytics.storage import apply_schema
from test_historical_risk_schema import SCHEMA_PATHS

SCHEMAS = [*SCHEMA_PATHS, Path(__file__).resolve().parents[1] / "sql" / "sqlite" / "010_parametric_var_es.sql"]


def test_migration_is_repeatable_and_enforces_run_identity(tmp_path):
    path = tmp_path / "stage5d.sqlite"
    apply_schema(path, SCHEMAS)
    apply_schema(path, SCHEMAS)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """INSERT INTO parametric_risk_run_summary
                   (parametric_run_id, requested_valuation_run_id, requested_exposure_run_id,
                    requested_replay_run_id, requested_historical_risk_run_id,
                    configuration_version, configuration_hash, rerun_version, run_status, started_at,
                    valuation_date, historical_start_date, historical_end_date)
                   VALUES ('same', 'same', 'same', 'same', 'same', 'stage5d-1.0', ?, 0, 'RUNNING', 'now',
                           '2025-12-31', '2023-01-01', '2025-12-31')""",
                ("0" * 64,),
            )
    finally:
        connection.close()
