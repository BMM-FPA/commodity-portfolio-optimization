from pathlib import Path
import sqlite3

from commodity_analytics.storage import apply_schema
from test_parametric_risk_schema import SCHEMAS as STAGE5D_SCHEMAS


ROOT = Path(__file__).resolve().parents[1]
STAGE5G_MIGRATION = ROOT / "sql" / "sqlite" / "013_stress_scenario_analysis.sql"


def test_migration_is_repeatable_and_foreign_keys_are_valid(tmp_path):
    path = tmp_path / "stage5g.sqlite"
    schemas = [*STAGE5D_SCHEMAS, STAGE5G_MIGRATION]
    apply_schema(path, schemas)
    apply_schema(path, schemas)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'stress_scenario_%'"
            )
        }
        assert tables == {
            "stress_scenario_run_summary", "stress_scenario_inputs",
            "stress_scenario_definitions", "stress_scenario_factor_shocks",
            "stress_scenario_group_coverage", "stress_scenario_pnl_results",
            "stress_scenario_aggregation_reconciliation", "stress_scenario_control_results",
        }
        views = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'view' AND name LIKE 'stress_scenario_%'"
            )
        }
        assert views == {
            "stress_scenario_pnl_reporting", "stress_scenario_factor_shock_reporting",
            "stress_scenario_coverage_reporting", "stress_scenario_aggregation_reporting",
            "stress_scenario_run_reconciliation",
        }
    finally:
        connection.close()
