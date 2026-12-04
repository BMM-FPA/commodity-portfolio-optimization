import sqlite3

from commodity_analytics.storage import apply_schema


def test_schema_creation_and_foreign_key_checks(tmp_path):
    database = tmp_path / "stage2a.sqlite"
    schema_paths = [
        "sql/sqlite/001_schema.sql",
        "sql/sqlite/002_views.sql",
    ]

    apply_schema(database, schema_paths)

    connection = sqlite3.connect(database)
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {
            "run_manifest",
            "validation_results",
            "markets",
            "calendar",
            "delivery_months",
            "fx_rates",
            "spot_prices",
            "forward_curves",
        } <= tables

        views = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'view'"
            )
        }
        assert {
            "fx_rates_chf_per_eur",
            "spot_prices_chf",
            "forward_curves_chf",
        } <= views

        foreign_key_check = connection.execute("PRAGMA foreign_key_check").fetchall()
        assert foreign_key_check == []
    finally:
        connection.close()
