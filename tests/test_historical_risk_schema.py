import sqlite3
from pathlib import Path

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
        (8, "historical_var_es"),
        (9, "historical_risk_group_coverage"),
    )
]


def test_stage5c_schema_and_reconciliation_view_are_created(tmp_path):
    database_path = tmp_path / "historical-risk.sqlite"
    apply_schema(database_path, SCHEMA_PATHS)
    connection = sqlite3.connect(database_path)
    try:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {
            "historical_risk_run_summary",
            "historical_risk_inputs",
            "historical_var_es",
            "historical_risk_control_results",
            "historical_risk_group_coverage",
        } <= tables
        views = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'view'"
            )
        }
        assert "historical_risk_run_reconciliation" in views
        assert "historical_var_es_reporting" in views
        assert "historical_risk_group_coverage_reconciliation" in views
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        var_es_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(historical_var_es)")
        }
        assert {
            "confidence_level",
            "observation_count",
            "tail_observation_mass",
            "value_at_risk_loss",
            "expected_shortfall_loss",
            "var_boundary_pnl",
            "es_tail_mean_pnl",
        } <= var_es_columns
        foreign_keys = connection.execute(
            "PRAGMA foreign_key_list(historical_var_es)"
        ).fetchall()
        assert any(row[2] == "pnl_run_summary" for row in foreign_keys)
    finally:
        connection.close()


def test_stage5c_migration_is_idempotent(tmp_path):
    database_path = tmp_path / "historical-risk-idempotent.sqlite"

    apply_schema(database_path, SCHEMA_PATHS)
    apply_schema(database_path, SCHEMA_PATHS)

    connection = sqlite3.connect(database_path)
    try:
        assert connection.execute(
            """
            SELECT COUNT(*) FROM sqlite_master
            WHERE type = 'table' AND name LIKE 'historical_%'
            """
        ).fetchone()[0] == 5
    finally:
        connection.close()


def test_coverage_migration_preserves_existing_stage5c_schema(tmp_path):
    database_path = tmp_path / "historical-risk-preserved-schema.sqlite"
    apply_schema(database_path, SCHEMA_PATHS[:-1])
    connection = sqlite3.connect(database_path)
    try:
        existing_schema = connection.execute(
            """
            SELECT type, name, sql
            FROM sqlite_master
            WHERE name LIKE 'historical_%'
            ORDER BY type, name
            """
        ).fetchall()
        existing_names = {row[1] for row in existing_schema}
        connection.executescript(
            (ROOT / "sql" / "sqlite" / "009_historical_risk_group_coverage.sql")
            .read_text(encoding="utf-8")
        )
        all_schema = connection.execute(
            """
            SELECT type, name, sql
            FROM sqlite_master
            WHERE name LIKE 'historical_%'
            ORDER BY type, name
            """
        ).fetchall()
        preserved_schema = [
            row for row in all_schema if row[1] in existing_names
        ]
        assert preserved_schema == existing_schema
    finally:
        connection.close()
