import sqlite3

import pytest

from test_stage5i_integration import monitoring_database
from test_stage5d_integration import ready_database


def test_coverage_constraints_reject_inconsistent_classification(monitoring_database):
    connection = monitoring_database
    connection.execute("""
        INSERT INTO limit_monitoring_run_summary (
            limit_monitoring_run_id, requested_lineage_json, configuration_hash, configuration_snapshot,
            monitoring_cutoff_utc, rerun_version, run_status, started_at
        ) VALUES ('SCHEMA-TEST', '{}', ?, '{}', '2026-01-01T00:00:00Z', 0, 'RUNNING', 'now')
    """, ("a" * 64,))
    try:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("""
                INSERT INTO limit_monitoring_group_coverage VALUES
                ('SCHEMA-TEST', 'PHYSICAL_POSITION', 'PORTFOLIO', 'PORT',
                 'FULLY_MEASURED', 1, 1, 0, 1, 0, 0, 0, NULL)
            """)
    finally:
        connection.rollback()
