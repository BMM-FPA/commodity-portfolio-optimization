import sqlite3
from pathlib import Path

import pytest

from commodity_analytics.stage3_config import load_stage3_config
from commodity_analytics.storage import apply_schema


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATHS = [
    ROOT / "sql" / "sqlite" / "001_schema.sql",
    ROOT / "sql" / "sqlite" / "002_views.sql",
    ROOT / "sql" / "sqlite" / "003_stage3_schema.sql",
]


def create_database(path):
    apply_schema(path, SCHEMA_PATHS)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def add_test_dimensions(connection):
    connection.execute(
        """
        INSERT INTO markets (
            market_id, commodity, market_name, price_currency, price_unit, is_synthetic
        ) VALUES ('APN', 'POWER', 'Alpine Power North', 'EUR', 'EUR/MWh', 1)
        """
    )
    connection.execute(
        """
        INSERT INTO calendar (
            calendar_date, year, month, day, day_of_week, is_weekday,
            is_business_day, calendar_version
        ) VALUES ('2025-12-01', 2025, 12, 1, 1, 1, 1, 'test')
        """
    )
    connection.execute(
        """
        INSERT INTO delivery_months (
            delivery_month, delivery_year, delivery_month_number,
            delivery_start_date, delivery_end_date, calendar_days
        ) VALUES ('2026-01-01', 2026, 1, '2026-01-01', '2026-01-31', 31)
        """
    )


def insert_open_contract(connection, **overrides):
    values = {
        "contract_id": "TEST-OPEN-001",
        "portfolio_id": "PORT-SYN-CHF-001",
        "book_id": "BOOK-STRATEGIC-FORWARD",
        "strategy": "TEST_STRATEGY",
        "contract_type": "FIXED_PRICE_FORWARD",
        "contract_status": "OPEN",
        "delivery_status": "PRE_DELIVERY",
        "direction": "BUY",
        "market_id": "APN",
        "counterparty_id": "CP-UTL-01",
        "trade_date": "2025-12-01",
        "delivery_start_month": "2026-01-01",
        "delivery_end_month": "2026-01-01",
        "nominal_period_quantity_mwh": 10.0,
        "quantity_unit": "MWh",
        "price_currency": "EUR",
        "price_unit": "EUR/MWh",
        "reporting_currency": "CHF",
        "maturity_bucket": "0-3_MONTHS",
        "risk_inclusion_flag": 1,
        "valuation_inclusion_flag": 1,
        "hedge_designation": "NONE",
        "hedge_relationship_id": None,
        "termination_date": None,
    }
    values.update(overrides)
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    connection.execute(
        f"INSERT INTO contracts ({columns}) VALUES ({placeholders})",
        tuple(values.values()),
    )


def test_stage3_schema_seeds_reference_data_and_allocation_targets(tmp_path):
    database = tmp_path / "stage3.sqlite"
    connection = create_database(database)
    try:
        config = load_stage3_config(
            ROOT / "config" / "stage3.toml",
            ROOT / "config" / "seeds.toml",
        )
        assert connection.execute("SELECT COUNT(*) FROM contracts").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM portfolios").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM books").fetchone()[0] == 5
        assert connection.execute("SELECT COUNT(*) FROM counterparties").fetchone()[0] == 25

        book_counts = dict(
            connection.execute(
                "SELECT book_id, expected_contract_count FROM books"
            ).fetchall()
        )
        assert book_counts == config.book_counts

        category_counts = dict(
            connection.execute(
                """
                SELECT counterparty_category, COUNT(*)
                FROM counterparties
                GROUP BY counterparty_category
                """
            ).fetchall()
        )
        assert category_counts == config.counterparty_category_counts

        type_targets = dict(
            connection.execute(
                """
                SELECT dimension_value, expected_count
                FROM contract_dimension_targets
                WHERE dimension_name = 'CONTRACT_TYPE'
                """
            ).fetchall()
        )
        assert type_targets == config.contract_allocation
        assert sum(type_targets.values()) == 1000

        reconciliation = connection.execute(
            """
            SELECT expected_count, actual_count, is_reconciled
            FROM stage3_reconciliation
            WHERE dimension_name = 'CONTRACT_TOTAL'
            """
        ).fetchone()
        assert reconciliation == (1000, 0, 0)
    finally:
        connection.close()


def test_schema_checks_status_combinations_and_open_inclusion_exceptions(tmp_path):
    connection = create_database(tmp_path / "stage3-checks.sqlite")
    try:
        add_test_dimensions(connection)
        insert_open_contract(connection)

        with pytest.raises(sqlite3.IntegrityError, match="blocking exception"):
            connection.execute(
                """
                UPDATE contracts SET risk_inclusion_flag = 0
                WHERE contract_id = 'TEST-OPEN-001'
                """
            )

        connection.execute(
            """
            INSERT INTO contract_control_exceptions (
                exception_id, contract_id, inclusion_scope, blocking_flag, reason
            ) VALUES ('EX-001', 'TEST-OPEN-001', 'RISK', 1, 'Test blocking exception')
            """
        )
        connection.execute(
            """
            UPDATE contracts SET risk_inclusion_flag = 0
            WHERE contract_id = 'TEST-OPEN-001'
            """
        )
        with pytest.raises(sqlite3.IntegrityError, match="Cannot remove"):
            connection.execute(
                "DELETE FROM contract_control_exceptions WHERE exception_id = 'EX-001'"
            )

        with pytest.raises(sqlite3.IntegrityError):
            insert_open_contract(
                connection,
                contract_id="TEST-INVALID-001",
                delivery_status="COMPLETED",
            )

        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_schema_enforces_foreign_keys_and_type_term_constraints(tmp_path):
    connection = create_database(tmp_path / "stage3-fk.sqlite")
    try:
        add_test_dimensions(connection)
        with pytest.raises(sqlite3.IntegrityError):
            insert_open_contract(connection, book_id="UNKNOWN-BOOK")

        insert_open_contract(connection)
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO fixed_forward_terms (contract_id, fixed_price_eur_mwh)
                VALUES ('TEST-OPEN-001', 0)
                """
            )

        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
