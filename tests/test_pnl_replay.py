import sqlite3
from dataclasses import replace
from calendar import monthrange
from datetime import date, datetime, timezone
from pathlib import Path

from commodity_analytics.exposure_engine import run_exposure
from commodity_analytics.pnl_replay import run_pnl_replay
from commodity_analytics.stage5_config import load_stage5a_config
from commodity_analytics.stage5b_config import load_stage5b_config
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
    )
]
STAGE5B_CONFIG = ROOT / "config" / "stage5b.toml"
STAGE5A_CONFIG = ROOT / "config" / "stage5.toml"
STAGE4_2_CONFIG = ROOT / "config" / "stage4_2.toml"
STAGE4_1_CONFIG = ROOT / "config" / "stage4.toml"
STAGE3_CONFIG = ROOT / "config" / "stage3.toml"
STAGE2A_CONFIG = ROOT / "config" / "stage2a.toml"
SEEDS_CONFIG = ROOT / "config" / "seeds.toml"
RUN_ID = "TEST-PNL-RUN"


def create_database(path):
    apply_schema(path, SCHEMA_PATHS)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def make_test_config():
    config = load_stage5b_config(
        STAGE5B_CONFIG,
        STAGE5A_CONFIG,
        STAGE4_2_CONFIG,
        STAGE4_1_CONFIG,
        STAGE3_CONFIG,
        STAGE2A_CONFIG,
        SEEDS_CONFIG,
    )
    return replace(
        config,
        historical_start_date=date(2025, 12, 30),
        historical_end_date=date(2025, 12, 31),
        expected_business_dates=2,
        expected_scenarios=1,
        expected_forward_curve_records=2 * 4 * 24,
        expected_fx_records=2,
    )


def make_stage5a_config():
    return load_stage5a_config(
        STAGE5A_CONFIG,
        STAGE4_2_CONFIG,
        STAGE4_1_CONFIG,
        STAGE3_CONFIG,
        SEEDS_CONFIG,
    )


def seed_base_data(connection, *, include_stage5a=True):
    connection.executemany(
        """
        INSERT INTO calendar (
            calendar_date, year, month, day, day_of_week, is_weekday,
            is_business_day, calendar_version
        ) VALUES (?, 2025, 12, ?, ?, 1, 1, 'test')
        """,
        [
            ("2025-12-30", 30, 2),
            ("2025-12-31", 31, 3),
        ],
    )
    delivery_months = []
    for rank in range(24):
        year, month = 2026, rank + 1
        while month > 12:
            year += 1
            month -= 12
        first = date(year, month, 1)
        last_day = monthrange(year, month)[1]
        delivery_months.append(
            (
                first.isoformat(),
                year,
                month,
                first.isoformat(),
                date(year, month, last_day).isoformat(),
                last_day,
            )
        )
    connection.executemany(
        """
        INSERT INTO delivery_months (
            delivery_month, delivery_year, delivery_month_number,
            delivery_start_date, delivery_end_date, calendar_days
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        delivery_months,
    )
    connection.execute(
        """
        INSERT INTO run_manifest (
            run_id, stage, generator_version, configuration_version,
            started_at, completed_at, run_status
        ) VALUES (
            ?, '4.2', 'test-1.0', 'stage4-2.0',
            '2025-12-31T00:00:00+00:00',
            '2025-12-31T00:01:00+00:00', 'SUCCESS'
        )
        """,
        (RUN_ID,),
    )
    connection.execute(
        """
        INSERT INTO valuation_runs (
            run_id, portfolio_id, valuation_date, reporting_currency,
            configuration_version
        ) VALUES (?, 'PORT-SYN-CHF-001', '2025-12-31', 'CHF', 'stage4-2.0')
        """,
        (RUN_ID,),
    )
    connection.executemany(
        """
        INSERT INTO markets (
            market_id, commodity, market_name, price_currency, price_unit,
            is_synthetic
        ) VALUES (?, ?, ?, 'EUR', 'EUR/MWh', 1)
        """,
        [
            ("APN", "POWER", "Alpine Power North"),
            ("APS", "POWER", "Alpine Power South"),
            ("HGG", "GAS", "Helvetic Gas Gate"),
            ("AGH", "GAS", "Alpine Gas Hub"),
        ],
    )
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
            'TEST-CONTRACT-001', 'PORT-SYN-CHF-001',
            'BOOK-STRATEGIC-FORWARD', 'TEST', 'FIXED_PRICE_FORWARD',
            'OPEN', 'PRE_DELIVERY', 'BUY', 'APN', 'CP-UTL-01',
            '2025-12-30', '2026-01-01', '2026-01-01', 10.0, 'MWh',
            'EUR', 'EUR/MWh', 'CHF', '0-3_MONTHS', 1, 1, 'NONE',
            NULL, NULL
        )
        """
    )
    connection.execute(
        """
        INSERT INTO fixed_forward_terms (contract_id, fixed_price_eur_mwh)
        VALUES ('TEST-CONTRACT-001', 70.0)
        """
    )
    connection.execute(
        """
        INSERT INTO contract_delivery_periods (
            contract_id, delivery_month, quantity_mwh, period_status
        ) VALUES ('TEST-CONTRACT-001', '2026-01-01', 10.0, 'PLANNED')
        """
    )
    connection.executemany(
        """
        INSERT INTO fx_rates (
            fx_date, currency_pair, quote_convention, rate_chf_per_eur,
            rate_type, generator_version, seed_id
        ) VALUES (?, 'EUR/CHF', 'CHF_PER_EUR', ?, 'SYNTHETIC_DAILY',
                  'stage2a-data-1.0', 260401)
        """,
        [("2025-12-30", 0.90), ("2025-12-31", 0.95)],
    )

    curve_rows = []
    for valuation_date in ("2025-12-30", "2025-12-31"):
        for market_index, market_id in enumerate(("APN", "APS", "HGG", "AGH")):
            for rank in range(1, 25):
                year, month = 2026, rank
                while month > 12:
                    year += 1
                    month -= 12
                delivery_month = date(year, month, 1).isoformat()
                if rank == 1:
                    price = 100.0 if valuation_date == "2025-12-30" else 80.0
                else:
                    price = 50.0 + market_index * 10 + rank
                curve_rows.append(
                    (
                        valuation_date,
                        market_id,
                        delivery_month,
                        price,
                        rank,
                        "SYNTHETIC_SEASONAL_BASIS",
                        "stage2a-data-1.0",
                        260403,
                    )
                )
    connection.executemany(
        """
        INSERT INTO forward_curves (
            valuation_date, market_id, delivery_month, forward_price_eur_mwh,
            curve_rank, curve_method, generator_version, seed_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        curve_rows,
    )
    connection.execute(
        """
        INSERT INTO valuation_contract_results (
            run_id, contract_id, outcome_status, method_code, policy_version,
            reason, total_value_eur, total_value_chf
        ) VALUES (
            ?, 'TEST-CONTRACT-001', 'VALUED', 'UNDISCOUNTED_FORWARD_MARK',
            'stage4-2.0', NULL, 100.0, 95.0
        )
        """,
        (RUN_ID,),
    )
    connection.execute(
        """
        INSERT INTO valuation_delivery_results (
            run_id, contract_id, valuation_date, delivery_month, market_id,
            quantity_mwh, fixed_price_eur_mwh, forward_price_eur_mwh,
            direction_sign, fx_date, fx_rate_chf_per_eur, value_eur, value_chf
        ) VALUES (
            ?, 'TEST-CONTRACT-001', '2025-12-31', '2026-01-01', 'APN',
            10.0, 70.0, 80.0, 1, '2025-12-31', 0.95, 100.0, 95.0
        )
        """,
        (RUN_ID,),
    )
    connection.execute(
        """
        INSERT INTO valuation_run_summary (
            run_id, coverage_status, policy_version, completed_at,
            selected_contract_count, valued_contract_count,
            excluded_contract_count, unsupported_contract_count,
            blocked_contract_count
        ) VALUES (
            ?, 'FULL', 'stage4-2.0', '2025-12-31T00:01:00+00:00',
            1, 1, 0, 0, 0
        )
        """,
        (RUN_ID,),
    )

    if include_stage5a:
        run_exposure(
            connection,
            RUN_ID,
            make_stage5a_config(),
            datetime(2025, 12, 31, 0, 2, tzinfo=timezone.utc),
        )


def test_replay_persists_one_hand_calculable_paired_scenario(tmp_path):
    connection = create_database(tmp_path / "pnl-replay.sqlite")
    try:
        seed_base_data(connection)
        assert connection.execute(
            "SELECT COUNT(*) FROM contract_exposures WHERE run_id = ?",
            (RUN_ID,),
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM exposure_aggregations WHERE run_id = ?",
            (RUN_ID,),
        ).fetchone()[0] == 6
        assert connection.execute(
            "SELECT COUNT(*) FROM exposure_control_results WHERE run_id = ?",
            (RUN_ID,),
        ).fetchone()[0] == 12
        result = run_pnl_replay(
            connection,
            RUN_ID,
            make_test_config(),
            datetime(2026, 1, 1, tzinfo=timezone.utc),
        )

        assert result.coverage_status == "FULL"
        assert result.scenario_count == 1
        row = connection.execute(
            """
            SELECT pnl_eur, pnl_chf, outcome_status
            FROM contract_pnl_results
            WHERE run_id = ? AND scenario_index = 1
            """,
            (RUN_ID,),
        ).fetchone()
        assert row[0] == -160.0
        assert abs(row[1] - (-155.16666666666666)) < 1e-9
        assert row[2] == "VALUED"

        scenario = connection.execute(
            """
            SELECT previous_date, scenario_date, fx_return,
                   factor_return_count, contract_result_count,
                   aggregation_count, is_reconciled
            FROM pnl_scenarios
            WHERE run_id = ? AND scenario_index = 1
            """,
            (RUN_ID,),
        ).fetchone()
        assert scenario[:2] == ("2025-12-30", "2025-12-31")
        assert abs(scenario[2] - (0.95 / 0.90 - 1.0)) < 1e-12
        assert scenario[3:] == (96, 1, 6, 1)

        summary = connection.execute(
            """
            SELECT coverage_status, scenario_count, contract_result_count,
                   aggregation_count, control_count, blocking_control_count,
                   is_reconciled
            FROM pnl_run_summary
            WHERE run_id = ?
            """,
            (RUN_ID,),
        ).fetchone()
        assert summary == ("FULL", 1, 1, 6, 10, 0, 1)
        assert connection.execute(
            "SELECT COUNT(*) FROM pnl_run_inputs WHERE run_id = ?",
            (RUN_ID,),
        ).fetchone()[0] == 5
        assert connection.execute(
            "SELECT is_reconciled FROM pnl_run_reconciliation WHERE run_id = ?",
            (RUN_ID,),
        ).fetchone()[0] == 1
    finally:
        connection.close()


def test_replay_fails_closed_when_stage5a_exposures_are_missing(tmp_path):
    connection = create_database(tmp_path / "pnl-no-exposures.sqlite")
    try:
        seed_base_data(connection, include_stage5a=False)
        result = run_pnl_replay(
            connection,
            RUN_ID,
            make_test_config(),
            datetime(2026, 1, 1, tzinfo=timezone.utc),
        )

        assert result.coverage_status == "FAILED"
        assert result.scenario_count == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM pnl_scenarios WHERE run_id = ?",
            (RUN_ID,),
        ).fetchone()[0] == 0
        assert connection.execute(
            """
            SELECT status
            FROM pnl_control_results
            WHERE run_id = ? AND control_name = 'stage5a_exposure_eligibility'
            """,
            (RUN_ID,),
        ).fetchone()[0] == "FAIL"
        summary = connection.execute(
            """
            SELECT coverage_status, blocking_control_count, is_reconciled
            FROM pnl_run_summary
            WHERE run_id = ?
            """,
            (RUN_ID,),
        ).fetchone()
        assert summary[0] == "FAILED"
        assert summary[1] > 0
        assert summary[2] == 0
    finally:
        connection.close()


def test_replay_rejects_duplicate_execution_for_same_run(tmp_path):
    connection = create_database(tmp_path / "pnl-duplicate.sqlite")
    try:
        seed_base_data(connection)
        config = make_test_config()
        timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
        run_pnl_replay(connection, RUN_ID, config, timestamp)

        try:
            run_pnl_replay(connection, RUN_ID, config, timestamp)
        except ValueError as error:
            assert "already exist" in str(error)
        else:
            raise AssertionError("A second replay for the same run must be rejected")
    finally:
        connection.close()
