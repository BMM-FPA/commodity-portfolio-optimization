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
        } <= tables
        views = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'view'"
            )
        }
        assert "historical_risk_run_reconciliation" in views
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
        ).fetchone()[0] == 4
    finally:
        connection.close()
