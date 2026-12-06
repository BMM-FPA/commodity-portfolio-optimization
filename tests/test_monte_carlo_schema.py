from pathlib import Path
import sqlite3

from commodity_analytics.storage import apply_schema
from test_parametric_risk_schema import SCHEMAS as STAGE5D_SCHEMAS


ROOT = Path(__file__).resolve().parents[1]
STAGE5E_MIGRATION = ROOT / "sql" / "sqlite" / "011_volatility_covariance_forecast.sql"
STAGE5F_MIGRATION = ROOT / "sql" / "sqlite" / "012_monte_carlo_var_es.sql"


def test_migration_is_repeatable_and_foreign_keys_are_valid(tmp_path):
    path = tmp_path / "stage5f.sqlite"
    schemas = [*STAGE5D_SCHEMAS, STAGE5E_MIGRATION, STAGE5F_MIGRATION]
    apply_schema(path, schemas)
    apply_schema(path, schemas)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'monte_carlo_%'"
            )
        }
        assert tables == {
            "monte_carlo_risk_run_summary", "monte_carlo_risk_inputs",
            "monte_carlo_factor_loadings", "monte_carlo_factorization_eigenvalues",
            "monte_carlo_risk_group_coverage", "monte_carlo_var_es",
            "monte_carlo_risk_batch_diagnostics", "monte_carlo_aggregation_reconciliation",
            "monte_carlo_risk_control_results",
        }
    finally:
        connection.close()
