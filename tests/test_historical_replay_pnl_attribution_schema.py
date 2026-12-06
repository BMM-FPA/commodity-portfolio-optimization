from pathlib import Path
import sqlite3

from commodity_analytics.storage import apply_schema
from test_parametric_risk_schema import SCHEMAS as STAGE5D_SCHEMAS

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "sql" / "sqlite" / "014_historical_replay_pnl_attribution.sql"


def test_migration_is_repeatable_and_foreign_keys_are_valid(tmp_path):
    path = tmp_path / "stage5h.sqlite"
    schemas = [*STAGE5D_SCHEMAS, MIGRATION]
    apply_schema(path, schemas)
    apply_schema(path, schemas)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        tables = {
            row[0] for row in connection.execute(
                """SELECT name FROM sqlite_master WHERE type = 'table'
                   AND name LIKE 'historical_replay_pnl_attribution_%'"""
            )
        }
        assert tables == {
            "historical_replay_pnl_attribution_run_summary",
            "historical_replay_pnl_attribution_inputs",
            "historical_replay_pnl_attribution_group_coverage",
            "historical_replay_pnl_attribution_factor_contributions",
            "historical_replay_pnl_attribution_group_components",
            "historical_replay_pnl_attribution_aggregation_reconciliation",
            "historical_replay_pnl_attribution_residual_investigations",
            "historical_replay_pnl_attribution_control_results",
        }
        views = {
            row[0] for row in connection.execute(
                """SELECT name FROM sqlite_master WHERE type = 'view'
                   AND name LIKE 'historical_replay_pnl_attribution_%'"""
            )
        }
        assert views == {
            "historical_replay_pnl_attribution_reporting",
            "historical_replay_pnl_attribution_factor_reporting",
            "historical_replay_pnl_attribution_coverage_reporting",
            "historical_replay_pnl_attribution_aggregation_reporting",
            "historical_replay_pnl_attribution_residual_investigation_reporting",
            "historical_replay_pnl_attribution_run_reconciliation",
        }
    finally:
        connection.close()
