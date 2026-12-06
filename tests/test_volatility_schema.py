from pathlib import Path
import sqlite3

from commodity_analytics.storage import apply_schema
from test_parametric_risk_schema import SCHEMAS


MIGRATION = Path(__file__).resolve().parents[1] / "sql" / "sqlite" / "011_volatility_covariance_forecast.sql"


def test_migration_is_repeatable_and_foreign_keys_are_valid(tmp_path):
    path = tmp_path / "stage5e.sqlite"
    apply_schema(path, [*SCHEMAS, MIGRATION])
    apply_schema(path, [*SCHEMAS, MIGRATION])
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
