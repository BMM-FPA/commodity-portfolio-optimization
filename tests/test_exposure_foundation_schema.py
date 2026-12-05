import sqlite3
from pathlib import Path

import pytest

from commodity_analytics.storage import apply_schema


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATHS = [
    ROOT / "sql" / "sqlite" / "001_schema.sql",
    ROOT / "sql" / "sqlite" / "002_views.sql",
    ROOT / "sql" / "sqlite" / "003_stage3_schema.sql",
    ROOT / "sql" / "sqlite" / "004_valuation_foundation.sql",
    ROOT / "sql" / "sqlite" / "005_valuation_results.sql",
    ROOT / "sql" / "sqlite" / "006_exposure_foundation.sql",
]


def create_database(path):
    apply_schema(path, SCHEMA_PATHS)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def seed_run(connection):
    connection.execute(
        """
        INSERT INTO calendar (
            calendar_date, year, month, day, day_of_week, is_weekday,
            is_business_day, calendar_version
        ) VALUES
            ('2025-12-01', 2025, 12, 1, 1, 1, 1, 'test'),
            ('2025-12-31', 2025, 12, 31, 3, 1, 1, 'test')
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
    connection.execute(
        """
        INSERT INTO markets (
            market_id, commodity, market_name, price_currency, price_unit,
            is_synthetic
        ) VALUES ('APN', 'POWER', 'Alpine Power North', 'EUR', 'EUR/MWh', 1)
        """
    )
    connection.execute(
        """
        INSERT INTO run_manifest (
            run_id, stage, generator_version, configuration_version,
            started_at, completed_at, run_status
        ) VALUES (
            'TEST-VAL-RUN', '4.2', 'test-1.0', 'stage4-2.0',
            '2025-12-31T00:00:00', '2025-12-31T00:01:00', 'SUCCESS'
        )
        """
    )
    connection.execute(
        """
        INSERT INTO valuation_runs (
            run_id, portfolio_id, valuation_date, reporting_currency,
            configuration_version
        ) VALUES (
            'TEST-VAL-RUN', 'PORT-SYN-CHF-001', '2025-12-31',
            'CHF', 'stage4-2.0'
        )
        """
    )


def seed_contract(connection, contract_id="TEST-CONTRACT-001"):
    connection.execute(
        """
        INSERT INTO contracts (
            contract_id, portfolio_id, book_id, strategy, contract_type,
            contract_status, delivery_status, direction, market_id,
            counterparty_id, trade_date, delivery_start_month,
            delivery_end_month, nominal_period_quantity_mwh, quantity_unit,
            price_currency, price_unit, reporting_currency, maturity_bucket,
            risk_inclusion_flag, valuation_inclusion_flag, hedge_designation,
            hedge_relationship_id, termination_date
        ) VALUES (
            ?, 'PORT-SYN-CHF-001', 'BOOK-STRATEGIC-FORWARD',
            'TEST', 'FIXED_PRICE_FORWARD', 'OPEN', 'PRE_DELIVERY', 'BUY',
            'APN', 'CP-UTL-01', '2025-12-01', '2026-01-01',
            '2026-01-01', 10.0, 'MWh', 'EUR', 'EUR/MWh', 'CHF',
            '0-3_MONTHS', 1, 1, 'NONE', NULL, NULL
        )
        """,
        (contract_id,),
    )
    connection.execute(
        """
        INSERT INTO contract_delivery_periods (
            contract_id, delivery_month, quantity_mwh, period_status
        ) VALUES (?, '2026-01-01', 10.0, 'PLANNED')
        """,
        (contract_id,),
    )
    connection.execute(
        """
        INSERT INTO fixed_forward_terms (
            contract_id, fixed_price_eur_mwh
        ) VALUES (?, 70.0)
        """,
        (contract_id,),
    )
    connection.execute(
        """
        INSERT INTO valuation_contract_results (
            run_id, contract_id, outcome_status, method_code, policy_version,
            reason, total_value_eur, total_value_chf
        ) VALUES (
            'TEST-VAL-RUN', ?, 'VALUED', 'UNDISCOUNTED_FORWARD_MARK',
            'stage4-2.0', NULL, 100.0, 95.0
        )
        """,
        (contract_id,),
    )


def insert_contract_exposure(connection, contract_id="TEST-CONTRACT-001", **overrides):
    values = {
        "run_id": "TEST-VAL-RUN",
        "contract_id": contract_id,
        "portfolio_id": "PORT-SYN-CHF-001",
        "book_id": "BOOK-STRATEGIC-FORWARD",
        "commodity": "POWER",
        "market_id": "APN",
        "contract_type": "FIXED_PRICE_FORWARD",
        "contract_status": "OPEN",
        "delivery_status": "PRE_DELIVERY",
        "direction": "BUY",
        "maturity_bucket": "0-3_MONTHS",
        "outcome_status": "VALUED",
        "valuation_inclusion_flag": 1,
        "buy_quantity_mwh": 10.0,
        "sell_quantity_mwh": 0.0,
        "gross_positive_mwh": 10.0,
        "gross_negative_mwh": 0.0,
        "net_mwh": 10.0,
        "absolute_gross_mwh": 10.0,
        "gross_positive_value_eur": 100.0,
        "gross_negative_value_eur": 0.0,
        "net_value_eur": 100.0,
        "net_value_chf": 95.0,
        "blocking_reason": None,
    }
    values.update(overrides)
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    connection.execute(
        f"INSERT INTO contract_exposures ({columns}) VALUES ({placeholders})",
        tuple(values.values()),
    )


def insert_summary(connection, **overrides):
    values = {
        "run_id": "TEST-VAL-RUN",
        "coverage_status": "FULL",
        "policy_version": "stage5a-1.0",
        "completed_at": "2025-12-31T00:01:00",
        "selected_contract_count": 1,
        "valued_contract_count": 1,
        "excluded_contract_count": 0,
        "unsupported_contract_count": 0,
        "blocked_contract_count": 0,
        "contract_exposure_count": 1,
        "aggregation_count": 1,
        "net_mwh": 10.0,
        "net_value_eur": 100.0,
        "net_value_chf": 95.0,
        "blocking_control_count": 0,
        "is_reconciled": 1,
    }
    values.update(overrides)
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    connection.execute(
        f"INSERT INTO exposure_run_summary ({columns}) VALUES ({placeholders})",
        tuple(values.values()),
    )


def test_stage5_schema_creates_requested_tables_and_view(tmp_path):
    connection = create_database(tmp_path / "stage5.sqlite")
    try:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {
            "exposure_run_summary",
            "contract_exposures",
            "exposure_aggregations",
            "exposure_control_results",
        } <= tables
        views = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'view'"
            )
        }
        assert "exposure_run_reconciliation" in views
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_contract_exposure_supports_buy_quantity_and_eur_chf_values(tmp_path):
    connection = create_database(tmp_path / "contract-exposure.sqlite")
    try:
        seed_run(connection)
        seed_contract(connection)
        insert_contract_exposure(connection)

        row = connection.execute(
            """
            SELECT outcome_status, buy_quantity_mwh, sell_quantity_mwh,
                   net_mwh, net_value_eur, net_value_chf
            FROM contract_exposures
            """
        ).fetchone()
        assert row == ("VALUED", 10.0, 0.0, 10.0, 100.0, 95.0)
    finally:
        connection.close()


def test_contract_exposure_supports_sell_sign_and_nonvalued_outcomes(tmp_path):
    connection = create_database(tmp_path / "sell-exposure.sqlite")
    try:
        seed_run(connection)
        seed_contract(connection)
        insert_contract_exposure(
            connection,
            direction="SELL",
            buy_quantity_mwh=0.0,
            sell_quantity_mwh=10.0,
            gross_positive_mwh=0.0,
            gross_negative_mwh=-10.0,
            net_mwh=-10.0,
            absolute_gross_mwh=10.0,
        )

        sell = connection.execute(
            "SELECT gross_negative_mwh, net_mwh FROM contract_exposures"
        ).fetchone()
        assert sell == (-10.0, -10.0)

        connection.execute("DELETE FROM contract_exposures")
        connection.execute(
            """
            UPDATE valuation_contract_results
            SET outcome_status = 'UNSUPPORTED',
                method_code = NULL,
                reason = 'Unsupported contract type',
                total_value_eur = NULL,
                total_value_chf = NULL
            WHERE run_id = 'TEST-VAL-RUN'
                AND contract_id = 'TEST-CONTRACT-001'
            """
        )
        insert_contract_exposure(
            connection,
            outcome_status="UNSUPPORTED",
            gross_positive_value_eur=None,
            gross_negative_value_eur=None,
            net_value_eur=None,
            net_value_chf=None,
            blocking_reason="Unsupported contract type",
        )
        unsupported = connection.execute(
            """
            SELECT outcome_status, net_value_eur, net_value_chf, blocking_reason
            FROM contract_exposures
            """
        ).fetchone()
        assert unsupported == (
            "UNSUPPORTED",
            None,
            None,
            "Unsupported contract type",
        )
    finally:
        connection.close()


def test_exposure_rejects_quantity_sign_and_valued_outcome_mismatches(tmp_path):
    connection = create_database(tmp_path / "exposure-checks.sqlite")
    try:
        seed_run(connection)
        seed_contract(connection)
        with pytest.raises(sqlite3.IntegrityError):
            insert_contract_exposure(
                connection,
                gross_positive_mwh=9.0,
            )
        with pytest.raises(sqlite3.IntegrityError):
            insert_contract_exposure(
                connection,
                outcome_status="UNSUPPORTED",
                gross_positive_value_eur=100.0,
                gross_negative_value_eur=None,
                net_value_eur=None,
                net_value_chf=None,
                blocking_reason="Unsupported",
            )
        with pytest.raises(sqlite3.IntegrityError):
            insert_contract_exposure(
                connection,
                outcome_status="VALUED",
                net_value_eur=None,
            )
    finally:
        connection.close()


def test_exposure_aggregations_support_dimensions_and_reconciliation(tmp_path):
    connection = create_database(tmp_path / "exposure-aggregations.sqlite")
    try:
        seed_run(connection)
        seed_contract(connection)
        insert_contract_exposure(connection)
        insert_summary(connection)

        for level, key in (
            ("PORTFOLIO", "PORT-SYN-CHF-001"),
            ("BOOK", "BOOK-STRATEGIC-FORWARD"),
            ("COMMODITY", "POWER"),
            ("MARKET", "APN"),
            ("DIRECTION", "BUY"),
            ("CONTRACT_STATUS", "OPEN"),
        ):
            connection.execute(
                """
                INSERT INTO exposure_aggregations (
                    run_id, aggregation_level, aggregation_key, commodity,
                    contract_count, valued_contract_count,
                    excluded_contract_count, unsupported_contract_count,
                    blocked_contract_count, buy_quantity_mwh,
                    sell_quantity_mwh, gross_positive_mwh,
                    gross_negative_mwh, net_mwh, absolute_gross_mwh,
                    gross_positive_value_eur, gross_negative_value_eur,
                    net_value_eur, net_value_chf
                ) VALUES (
                    'TEST-VAL-RUN', ?, ?, ?,
                    1, 1, 0, 0, 0, 10.0, 0.0, 10.0, 0.0, 10.0, 10.0,
                    100.0, 0.0, 100.0, 95.0
                )
                """,
                (
                    level,
                    key,
                    "POWER" if level in ("COMMODITY", "MARKET") else None,
                ),
            )

        count = connection.execute(
            "SELECT COUNT(*) FROM exposure_aggregations"
        ).fetchone()[0]
        assert count == 6
        row = connection.execute(
            """
            SELECT is_reconciled, actual_contract_exposure_count,
                   actual_net_mwh, actual_net_value_eur, actual_net_value_chf
            FROM exposure_run_reconciliation
            """
        ).fetchone()
        assert row == (1, 1, 10.0, 100.0, 95.0)
    finally:
        connection.close()


def test_summary_supports_full_partial_failed_and_blocking_evidence(tmp_path):
    connection = create_database(tmp_path / "summary-coverage.sqlite")
    try:
        seed_run(connection)
        seed_contract(connection)
        insert_contract_exposure(connection)

        insert_summary(connection)
        connection.execute(
            "DELETE FROM exposure_run_summary WHERE run_id = 'TEST-VAL-RUN'"
        )

        connection.execute(
            """
            INSERT INTO exposure_control_results (
                run_id, control_name, dataset_name, severity,
                expected_value, observed_value, status,
                exception_message, checked_at
            ) VALUES (
                'TEST-VAL-RUN', 'TEST-BLOCK', 'CONTRACTS', 'BLOCKING',
                'valid', 'invalid', 'FAIL', 'Test failure',
                '2025-12-31T00:01:00'
            )
            """
        )
        insert_summary(
            connection,
            coverage_status="FAILED",
            valued_contract_count=0,
            blocked_contract_count=1,
            contract_exposure_count=1,
            net_mwh=0.0,
            net_value_eur=None,
            net_value_chf=None,
            is_reconciled=0,
        )

        with pytest.raises(sqlite3.IntegrityError):
            insert_summary(
                connection,
                coverage_status="PARTIAL",
                unsupported_contract_count=0,
            )
    finally:
        connection.close()
