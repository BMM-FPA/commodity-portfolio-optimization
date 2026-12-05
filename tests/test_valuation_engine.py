import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from commodity_analytics.stage4_2_config import load_stage4_2_config
from commodity_analytics.storage import apply_schema
from commodity_analytics.valuation_engine import run_valuation


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATHS = [
    ROOT / "sql" / "sqlite" / "001_schema.sql",
    ROOT / "sql" / "sqlite" / "002_views.sql",
    ROOT / "sql" / "sqlite" / "003_stage3_schema.sql",
    ROOT / "sql" / "sqlite" / "004_valuation_foundation.sql",
    ROOT / "sql" / "sqlite" / "005_valuation_results.sql",
]
CONFIG = load_stage4_2_config(
    ROOT / "config" / "stage4_2.toml",
    ROOT / "config" / "stage4.toml",
    ROOT / "config" / "stage3.toml",
    ROOT / "config" / "seeds.toml",
)
VALUATION_DATE = "2025-12-31"
TRADE_DATE = "2025-12-01"
RUN_ID = "TEST-STAGE42C-RUN"
COMPLETED_AT = datetime(2025, 12, 31, 12, 0, tzinfo=timezone.utc)


def create_database(path, *, include_fx=True):
    apply_schema(path, SCHEMA_PATHS)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.row_factory = sqlite3.Row
    seed_dimensions(connection, include_fx=include_fx)
    insert_run(connection)
    return connection


def seed_dimensions(connection, *, include_fx):
    connection.executemany(
        """
        INSERT INTO calendar (
            calendar_date, year, month, day, day_of_week, is_weekday,
            is_business_day, calendar_version
        ) VALUES (?, ?, ?, ?, ?, 1, 1, 'test')
        """,
        [
            (TRADE_DATE, 2025, 12, 1, 1),
            (VALUATION_DATE, 2025, 12, 31, 3),
        ],
    )
    connection.executemany(
        """
        INSERT INTO delivery_months (
            delivery_month, delivery_year, delivery_month_number,
            delivery_start_date, delivery_end_date, calendar_days
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        [
            ("2026-01-01", 2026, 1, "2026-01-01", "2026-01-31", 31),
            ("2026-02-01", 2026, 2, "2026-02-01", "2026-02-28", 28),
        ],
    )
    connection.execute(
        """
        INSERT INTO markets (
            market_id, commodity, market_name, price_currency, price_unit,
            is_synthetic
        ) VALUES ('APN', 'POWER', 'Alpine Power North', 'EUR', 'EUR/MWh', 1)
        """
    )
    if include_fx:
        connection.execute(
            """
            INSERT INTO fx_rates (
                fx_date, currency_pair, quote_convention, rate_chf_per_eur,
                rate_type, generator_version, seed_id
            ) VALUES (?, 'EUR/CHF', 'CHF_PER_EUR', 0.95, 'TEST', 'test-1.0', 260401)
            """,
            (VALUATION_DATE,),
        )


def insert_run(connection):
    connection.execute(
        """
        INSERT INTO run_manifest (
            run_id, stage, generator_version, configuration_version,
            started_at, run_status
        ) VALUES (?, '4.2', 'test-1.0', 'stage4-2.0',
                  '2025-12-31T11:00:00+00:00', 'RUNNING')
        """,
        (RUN_ID,),
    )
    connection.execute(
        """
        INSERT INTO valuation_runs (
            run_id, portfolio_id, valuation_date, reporting_currency,
            configuration_version
        ) VALUES (?, 'PORT-SYN-CHF-001', ?, 'CHF', 'stage4-2.0')
        """,
        (RUN_ID, VALUATION_DATE),
    )


def insert_contract(
    connection,
    contract_id,
    *,
    contract_type="FIXED_PRICE_FORWARD",
    contract_status="OPEN",
    delivery_status="PRE_DELIVERY",
    direction="BUY",
    start_month="2026-01-01",
    end_month="2026-01-01",
    quantity=10.0,
    valuation_inclusion=1,
    fixed_price=70.0,
    add_terms=True,
    period_status="PLANNED",
):
    if contract_status == "OPEN":
        maturity_bucket = "0-3_MONTHS"
        risk_inclusion = 1
        valuation_flag = 1
    else:
        maturity_bucket = "NOT_APPLICABLE"
        risk_inclusion = 0
        valuation_flag = 0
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
            ?, 'PORT-SYN-CHF-001', 'BOOK-STRATEGIC-FORWARD', 'TEST',
            ?, ?, ?, ?, 'APN', 'CP-UTL-01', ?, ?, ?, ?, 'MWh', 'EUR',
            'EUR/MWh', 'CHF', ?, ?, ?, 'NONE', NULL, NULL
        )
        """,
        (
            contract_id,
            contract_type,
            contract_status,
            delivery_status,
            direction,
            TRADE_DATE,
            start_month,
            end_month,
            quantity,
            maturity_bucket,
            risk_inclusion,
            valuation_flag if valuation_inclusion == 1 else 1,
        ),
    )
    if add_terms and contract_type == "FIXED_PRICE_FORWARD":
        connection.execute(
            """
            INSERT INTO fixed_forward_terms (contract_id, fixed_price_eur_mwh)
            VALUES (?, ?)
            """,
            (contract_id, fixed_price),
        )
    for month in _months(start_month, end_month):
        connection.execute(
            """
            INSERT INTO contract_delivery_periods (
                contract_id, delivery_month, quantity_mwh, period_status
            ) VALUES (?, ?, ?, ?)
            """,
            (contract_id, month, quantity, period_status),
        )


def _months(start_month, end_month):
    start_year, start_value = map(int, start_month[:7].split("-"))
    end_year, end_value = map(int, end_month[:7].split("-"))
    result = []
    year, month = start_year, start_value
    while (year, month) <= (end_year, end_value):
        result.append(f"{year:04d}-{month:02d}-01")
        if month == 12:
            year, month = year + 1, 1
        else:
            month += 1
    return result


def insert_curve(connection, delivery_month, price, market_id="APN"):
    connection.execute(
        """
        INSERT INTO forward_curves (
            valuation_date, market_id, delivery_month, forward_price_eur_mwh,
            curve_rank, curve_method, generator_version, seed_id
        ) VALUES (?, ?, ?, ?, ?, 'TEST', 'test-1.0', 260403)
        """,
        (
            VALUATION_DATE,
            market_id,
            delivery_month,
            price,
            1 if delivery_month == "2026-01-01" else 2,
        ),
    )


def execute(connection):
    return run_valuation(connection, RUN_ID, CONFIG, COMPLETED_AT)


def test_engine_persists_supported_buy_and_sell_forwards_with_chf_conversion(
    tmp_path,
):
    connection = create_database(tmp_path / "fixed-forward.sqlite")
    try:
        insert_contract(
            connection,
            "BUY-FORWARD",
            start_month="2026-01-01",
            end_month="2026-02-01",
            quantity=10.0,
            fixed_price=70.0,
        )
        insert_contract(
            connection,
            "SELL-FORWARD",
            contract_type="FIXED_PRICE_FORWARD",
            direction="SELL",
            quantity=4.0,
            fixed_price=90.0,
        )
        insert_curve(connection, "2026-01-01", 80.0)
        insert_curve(connection, "2026-02-01", 75.0)
        connection.commit()

        summary = execute(connection)

        assert summary.coverage_status == "FULL"
        assert summary.selected_contract_count == 2
        assert summary.valued_contract_count == 2
        assert summary.excluded_contract_count == 0
        assert summary.unsupported_contract_count == 0
        assert summary.blocked_contract_count == 0

        results = {
            row["contract_id"]: row
            for row in connection.execute(
                """
                SELECT contract_id, outcome_status, total_value_eur,
                       total_value_chf, method_code
                FROM valuation_contract_results
                """
            )
        }
        assert results["BUY-FORWARD"]["outcome_status"] == "VALUED"
        assert results["BUY-FORWARD"]["total_value_eur"] == pytest.approx(150.0)
        assert results["BUY-FORWARD"]["total_value_chf"] == pytest.approx(142.5)
        assert results["SELL-FORWARD"]["total_value_eur"] == pytest.approx(40.0)
        assert results["SELL-FORWARD"]["total_value_chf"] == pytest.approx(38.0)
        assert all(
            row["method_code"] == "UNDISCOUNTED_FORWARD_MARK"
            for row in results.values()
        )

        components = connection.execute(
            """
            SELECT contract_id, delivery_month, direction_sign,
                   value_eur, value_chf, fx_rate_chf_per_eur
            FROM valuation_delivery_results
            ORDER BY contract_id, delivery_month
            """
        ).fetchall()
        assert len(components) == 3
        assert [component["direction_sign"] for component in components] == [
            1,
            1,
            -1,
        ]
        assert [component["value_eur"] for component in components] == [
            100.0,
            50.0,
            40.0,
        ]
        assert all(component["fx_rate_chf_per_eur"] == 0.95 for component in components)
        assert tuple(connection.execute(
            """
            SELECT coverage_status, selected_contract_count,
                   valued_contract_count, excluded_contract_count,
                   unsupported_contract_count, blocked_contract_count
            FROM valuation_run_summary
            """
        ).fetchone()) == ("FULL", 2, 2, 0, 0, 0)
        assert connection.execute(
            "SELECT run_status FROM run_manifest WHERE run_id = ?",
            (RUN_ID,),
        ).fetchone()[0] == "SUCCESS"
        assert connection.execute(
            "SELECT is_reconciled FROM valuation_run_reconciliation"
        ).fetchone()[0] == 1
    finally:
        connection.close()


def test_engine_emits_excluded_unsupported_and_exception_excluded_outcomes(
    tmp_path,
):
    connection = create_database(tmp_path / "explicit-outcomes.sqlite")
    try:
        insert_contract(
            connection,
            "CLOSED-CONTRACT",
            contract_status="SETTLED",
            delivery_status="COMPLETED",
        )
        insert_contract(
            connection,
            "FLOATING-CONTRACT",
            contract_type="FLOATING_PRICE",
        )
        insert_contract(
            connection,
            "IN-DELIVERY-FORWARD",
            delivery_status="IN_DELIVERY",
        )
        insert_contract(connection, "EXCEPTION-EXCLUDED")
        connection.execute(
            """
            INSERT INTO contract_control_exceptions (
                exception_id, contract_id, inclusion_scope, blocking_flag, reason
            ) VALUES (
                'EX-VALUATION', 'EXCEPTION-EXCLUDED', 'VALUATION', 1,
                'Excluded under approved valuation control'
            )
            """
        )
        connection.execute(
            """
            UPDATE contracts SET valuation_inclusion_flag = 0
            WHERE contract_id = 'EXCEPTION-EXCLUDED'
            """
        )
        connection.commit()

        summary = execute(connection)
        outcomes = {
            row["contract_id"]: (row["outcome_status"], row["reason"])
            for row in connection.execute(
                """
                SELECT contract_id, outcome_status, reason
                FROM valuation_contract_results
                """
            )
        }

        assert summary.coverage_status == "PARTIAL"
        assert summary.selected_contract_count == 4
        assert summary.excluded_contract_count == 2
        assert summary.unsupported_contract_count == 2
        assert outcomes["CLOSED-CONTRACT"][0] == "EXCLUDED"
        assert outcomes["EXCEPTION-EXCLUDED"][0] == "EXCLUDED"
        assert outcomes["FLOATING-CONTRACT"][0] == "UNSUPPORTED"
        assert outcomes["IN-DELIVERY-FORWARD"][0] == "UNSUPPORTED"
        assert all(
            outcome[1] and outcome[1].strip()
            for outcome in outcomes.values()
        )
        assert connection.execute(
            """
            SELECT COUNT(*) FROM valuation_contract_results
            WHERE outcome_status <> 'VALUED'
                AND (total_value_eur IS NOT NULL OR total_value_chf IS NOT NULL)
            """
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT run_status FROM run_manifest WHERE run_id = ?",
            (RUN_ID,),
        ).fetchone()[0] == "SUCCESS"
    finally:
        connection.close()


@pytest.mark.parametrize(
    ("failure_case", "expected_reason"),
    [
        ("missing_curve", "Forward curve is missing"),
        ("missing_terms", "Fixed-forward terms are missing"),
        ("missing_fx", "Valuation-date EUR/CHF rate"),
        ("non_planned_period", "PLANNED delivery periods"),
    ],
)
def test_engine_blocks_contract_when_required_valuation_input_is_invalid(
    tmp_path, failure_case, expected_reason
):
    connection = create_database(
        tmp_path / f"blocked-{failure_case}.sqlite",
        include_fx=failure_case != "missing_fx",
    )
    try:
        insert_contract(
            connection,
            "BLOCKED-CONTRACT",
            add_terms=failure_case != "missing_terms",
            period_status=(
                "DELIVERED" if failure_case == "non_planned_period" else "PLANNED"
            ),
        )
        if failure_case != "missing_curve":
            insert_curve(connection, "2026-01-01", 80.0)
        connection.commit()

        summary = execute(connection)

        assert summary.coverage_status == "FAILED"
        assert summary.blocked_contract_count == 1
        result = connection.execute(
            """
            SELECT outcome_status, method_code, reason,
                   total_value_eur, total_value_chf
            FROM valuation_contract_results
            WHERE contract_id = 'BLOCKED-CONTRACT'
            """
        ).fetchone()
        assert result["outcome_status"] == "BLOCKED"
        assert result["method_code"] is None
        assert expected_reason in result["reason"]
        assert result["total_value_eur"] is None
        assert result["total_value_chf"] is None
        assert connection.execute(
            "SELECT COUNT(*) FROM valuation_delivery_results"
        ).fetchone()[0] == 0
        assert connection.execute(
            """
            SELECT COUNT(*) FROM validation_results
            WHERE run_id = ? AND severity = 'BLOCKING' AND status = 'FAIL'
            """,
            (RUN_ID,),
        ).fetchone()[0] == 1
        assert tuple(connection.execute(
            """
            SELECT coverage_status, blocked_contract_count
            FROM valuation_run_summary
            """
        ).fetchone()) == ("FAILED", 1)
        assert connection.execute(
            "SELECT run_status FROM run_manifest WHERE run_id = ?",
            (RUN_ID,),
        ).fetchone()[0] == "FAILED"
    finally:
        connection.close()


def test_engine_rejects_repeated_run_without_partial_mutation(tmp_path):
    connection = create_database(tmp_path / "duplicate-run.sqlite")
    try:
        insert_contract(connection, "VALID-FORWARD")
        insert_curve(connection, "2026-01-01", 80.0)
        connection.commit()
        execute(connection)
        previous_count = connection.execute(
            "SELECT COUNT(*) FROM valuation_contract_results"
        ).fetchone()[0]

        with pytest.raises(ValueError, match="outputs already exist"):
            execute(connection)

        assert connection.execute(
            "SELECT COUNT(*) FROM valuation_contract_results"
        ).fetchone()[0] == previous_count
    finally:
        connection.close()


def test_engine_rejects_run_manifest_that_is_not_stage42_running(tmp_path):
    connection = create_database(tmp_path / "invalid-run.sqlite")
    try:
        connection.execute(
            "UPDATE run_manifest SET run_status = 'SUCCESS' WHERE run_id = ?",
            (RUN_ID,),
        )
        connection.commit()

        with pytest.raises(ValueError, match="not eligible"):
            execute(connection)
        assert connection.execute(
            "SELECT COUNT(*) FROM valuation_contract_results"
        ).fetchone()[0] == 0
    finally:
        connection.close()


def test_engine_rolls_back_outputs_when_component_insert_fails(tmp_path):
    connection = create_database(tmp_path / "rollback.sqlite")
    try:
        insert_contract(connection, "VALID-FORWARD")
        insert_curve(connection, "2026-01-01", 80.0)
        connection.execute(
            """
            CREATE TRIGGER reject_delivery_result
            BEFORE INSERT ON valuation_delivery_results
            BEGIN
                SELECT RAISE(ABORT, 'test failure');
            END
            """
        )
        connection.commit()

        with pytest.raises(sqlite3.IntegrityError, match="test failure"):
            execute(connection)

        assert connection.execute(
            "SELECT COUNT(*) FROM valuation_contract_results"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM valuation_run_summary"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT run_status FROM run_manifest WHERE run_id = ?",
            (RUN_ID,),
        ).fetchone()[0] == "RUNNING"
    finally:
        connection.close()
