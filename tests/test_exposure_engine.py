import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from commodity_analytics.exposure_engine import _signed_schedule_quantity, run_exposure
from commodity_analytics.generate_contracts import generate_contracts
from commodity_analytics.stage3_config import load_stage3_config
from commodity_analytics.stage5_config import load_stage5a_config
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
    )
]
STAGE5A_CONFIG = ROOT / "config" / "stage5.toml"
STAGE4_2_CONFIG = ROOT / "config" / "stage4_2.toml"
STAGE4_1_CONFIG = ROOT / "config" / "stage4.toml"
STAGE3_CONFIG = ROOT / "config" / "stage3.toml"
SEEDS_CONFIG = ROOT / "config" / "seeds.toml"
RUN_ID = "TEST-EXPOSURE-RUN"


def create_database(path):
    apply_schema(path, SCHEMA_PATHS)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def make_config():
    return load_stage5a_config(
        STAGE5A_CONFIG,
        STAGE4_2_CONFIG,
        STAGE4_1_CONFIG,
        STAGE3_CONFIG,
        SEEDS_CONFIG,
    )


def test_generated_stage3_schedules_pass_stage5a_lifecycle_validation():
    portfolio = generate_contracts(load_stage3_config(STAGE3_CONFIG, SEEDS_CONFIG))
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript("""
            CREATE TABLE contracts (
                contract_id TEXT PRIMARY KEY, contract_status TEXT, delivery_status TEXT,
                direction TEXT, delivery_start_month TEXT, delivery_end_month TEXT
            );
            CREATE TABLE contract_delivery_periods (
                contract_id TEXT REFERENCES contracts, delivery_month TEXT,
                quantity_mwh REAL, period_status TEXT,
                PRIMARY KEY (contract_id, delivery_month)
            );
        """)
        connection.executemany(
            "INSERT INTO contracts VALUES (?, ?, ?, ?, ?, ?)",
            [tuple(contract[key] for key in (
                "contract_id", "contract_status", "delivery_status", "direction",
                "delivery_start_month", "delivery_end_month",
            )) for contract in portfolio.contracts],
        )
        generated_periods = [
            tuple(period[key] for key in (
                "contract_id", "delivery_month", "quantity_mwh", "period_status",
            ))
            for period in portfolio.delivery_periods
        ]
        connection.executemany(
            "INSERT INTO contract_delivery_periods VALUES (?, ?, ?, ?)", generated_periods,
        )
        assert connection.execute(
            "SELECT contract_id, delivery_month, quantity_mwh, period_status "
            "FROM contract_delivery_periods ORDER BY contract_id, delivery_month"
        ).fetchall() == sorted(generated_periods)
        connection.row_factory = sqlite3.Row
        open_contracts = connection.execute(
            "SELECT * FROM contracts WHERE contract_status='OPEN' ORDER BY contract_id"
        ).fetchall()
        assert len(open_contracts) == 800
        assert sum(contract["delivery_status"] == "IN_DELIVERY" for contract in open_contracts) == 300
        for contract in open_contracts:
            periods = connection.execute(
                "SELECT * FROM contract_delivery_periods WHERE contract_id=? ORDER BY delivery_month",
                (contract["contract_id"],),
            ).fetchall()
            buy, sell, months = _signed_schedule_quantity(contract, periods, date(2025, 12, 31))
            planned = [period for period in periods if period["period_status"] == "PLANNED"]
            assert months == tuple(period["delivery_month"] for period in planned)
            quantity = sum(period["quantity_mwh"] for period in planned)
            assert buy == pytest.approx(quantity if contract["direction"] == "BUY" else 0.0)
            assert sell == pytest.approx(quantity if contract["direction"] == "SELL" else 0.0)
    finally:
        connection.close()


def seed_source(connection, outcomes, *, omit_results=False):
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
        INSERT INTO fx_rates (
            fx_date, currency_pair, quote_convention, rate_chf_per_eur,
            rate_type, generator_version, seed_id
        ) VALUES (
            '2025-12-31', 'EUR/CHF', 'CHF_PER_EUR', 0.95,
            'TEST', 'test-1.0', 260401
        )
        """
    )
    connection.execute(
        """
        INSERT INTO forward_curves (
            valuation_date, market_id, delivery_month, forward_price_eur_mwh,
            curve_rank, curve_method, generator_version, seed_id
        ) VALUES (
            '2025-12-31', 'APN', '2026-01-01', 80.0,
            1, 'TEST', 'test-1.0', 260403
        )
        """
    )
    blocked_count = sum(outcome == "BLOCKED" for outcome, _, _ in outcomes)
    unsupported_count = sum(
        outcome == "UNSUPPORTED" for outcome, _, _ in outcomes
    )
    coverage = (
        "FAILED" if blocked_count else "PARTIAL" if unsupported_count else "FULL"
    )
    connection.execute(
        """
        INSERT INTO run_manifest (
            run_id, stage, generator_version, configuration_version,
            started_at, completed_at, run_status
        ) VALUES (
            ?, '4.2', 'test-1.0', 'stage4-2.0',
            '2025-12-31T00:00:00+00:00',
            '2025-12-31T00:01:00+00:00', ?
        )
        """,
        (RUN_ID, "FAILED" if blocked_count else "SUCCESS"),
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

    for index, (outcome, contract_type, direction) in enumerate(outcomes, start=1):
        contract_id = f"CONTRACT-{index:03d}"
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
                ?, 'PORT-SYN-CHF-001', 'BOOK-STRATEGIC-FORWARD', 'TEST', ?,
                'OPEN', 'PRE_DELIVERY', ?, 'APN', 'CP-UTL-01', '2025-12-01',
                '2026-01-01', '2026-01-01', 10.0, 'MWh', 'EUR', 'EUR/MWh',
                'CHF', '0-3_MONTHS', 1, 1, 'NONE', NULL, NULL
            )
            """,
            (contract_id, contract_type, direction),
        )
        quantity = 10.0 if direction == "BUY" else 5.0
        connection.execute(
            """
            INSERT INTO contract_delivery_periods (
                contract_id, delivery_month, quantity_mwh, period_status
            ) VALUES (?, '2026-01-01', ?, 'PLANNED')
            """,
            (contract_id, quantity),
        )
        if not omit_results:
            is_valued = outcome == "VALUED"
            is_blocked = outcome == "BLOCKED"
            connection.execute(
                """
                INSERT INTO valuation_contract_results (
                    run_id, contract_id, outcome_status, method_code,
                    policy_version, reason, total_value_eur, total_value_chf
                ) VALUES (?, ?, ?, ?, 'stage4-2.0', ?, ?, ?)
                """,
                (
                    RUN_ID,
                    contract_id,
                    outcome,
                    "UNDISCOUNTED_FORWARD_MARK" if is_valued else None,
                    "Invalid FX input" if is_blocked else (
                        f"Test {outcome.lower()}" if not is_valued else None
                    ),
                    100.0 if is_valued else None,
                    95.0 if is_valued else None,
                ),
            )
            if is_valued:
                sign = 1 if direction == "BUY" else -1
                eur_value = 100.0 * sign
                chf_value = 95.0 * sign
                connection.execute(
                    """
                    INSERT INTO valuation_delivery_results (
                        run_id, contract_id, valuation_date, delivery_month,
                        market_id, quantity_mwh, fixed_price_eur_mwh,
                        forward_price_eur_mwh, direction_sign, fx_date,
                        fx_rate_chf_per_eur, value_eur, value_chf
                    ) VALUES (?, ?, '2025-12-31', '2026-01-01', 'APN', ?,
                              70.0, 80.0, ?, '2025-12-31', 0.95, ?, ?)
                    """,
                    (
                        RUN_ID,
                        contract_id,
                        quantity,
                        sign,
                        eur_value,
                        chf_value,
                    ),
                )
            elif is_blocked:
                connection.execute(
                    """
                    INSERT INTO validation_results (
                        validation_result_id, run_id, dataset_name, check_name,
                        severity, expected_value, observed_value, status,
                        exception_message, checked_at
                    ) VALUES (
                        ?, ?, 'VALUATION', 'FIXED_FORWARD_INPUTS', 'BLOCKING',
                        'valid valuation inputs', 'invalid test input', 'FAIL',
                        'Invalid FX input', '2025-12-31T00:01:00+00:00'
                    )
                    """,
                    (f"{RUN_ID}:BLOCKED:{contract_id}", RUN_ID),
                )

    if not omit_results:
        counts = {
            outcome: sum(row[0] == outcome for row in outcomes)
            for outcome in ("VALUED", "EXCLUDED", "UNSUPPORTED", "BLOCKED")
        }
        connection.execute(
            """
            INSERT INTO valuation_run_summary (
                run_id, coverage_status, policy_version, completed_at,
                selected_contract_count, valued_contract_count,
                excluded_contract_count, unsupported_contract_count,
                blocked_contract_count
            ) VALUES (?, ?, 'stage4-2.0', '2025-12-31T00:01:00+00:00',
                      ?, ?, ?, ?, ?)
            """,
            (
                RUN_ID,
                coverage,
                len(outcomes),
                counts["VALUED"],
                counts["EXCLUDED"],
                counts["UNSUPPORTED"],
                counts["BLOCKED"],
            ),
        )
    else:
        connection.execute(
            """
            INSERT INTO valuation_run_summary (
                run_id, coverage_status, policy_version, completed_at,
                selected_contract_count, valued_contract_count,
                excluded_contract_count, unsupported_contract_count,
                blocked_contract_count
            ) VALUES (?, 'FULL', 'stage4-2.0',
                      '2025-12-31T00:01:00+00:00', ?, ?, 0, 0, 0)
            """,
            (RUN_ID, len(outcomes), len(outcomes)),
        )


def test_generates_contract_exposures_aggregations_and_reconciled_summary(tmp_path):
    connection = create_database(tmp_path / "exposure.sqlite")
    try:
        seed_source(connection, [("VALUED", "FIXED_PRICE_FORWARD", "BUY")])
        summary = run_exposure(
            connection,
            RUN_ID,
            make_config(),
            datetime(2026, 1, 1, tzinfo=timezone.utc),
        )

        assert summary.coverage_status == "FULL"
        assert summary.selected_contract_count == 1
        assert summary.contract_exposure_count == 1
        assert summary.aggregation_count == 6
        assert summary.net_mwh == 10.0
        assert summary.net_value_eur == 100.0
        assert summary.net_value_chf == 95.0
        assert summary.is_reconciled

        row = connection.execute(
            """
            SELECT delivery_status, maturity_bucket, outcome_status,
                   buy_quantity_mwh, sell_quantity_mwh, net_mwh,
                   gross_positive_value_eur, gross_negative_value_eur,
                   net_value_eur, net_value_chf
            FROM contract_exposures
            """
        ).fetchone()
        assert row == (
            "PRE_DELIVERY",
            "0-3_MONTHS",
            "VALUED",
            10.0,
            0.0,
            10.0,
            100.0,
            0.0,
            100.0,
            95.0,
        )
        assert connection.execute(
            "SELECT COUNT(*) FROM exposure_control_results"
        ).fetchone()[0] == 12
        assert connection.execute(
            """
            SELECT is_reconciled
            FROM exposure_run_reconciliation
            WHERE run_id = ?
            """,
            (RUN_ID,),
        ).fetchone()[0] == 1
    finally:
        connection.close()


def test_unsupported_contract_yields_partial_signed_exposure(tmp_path):
    connection = create_database(tmp_path / "partial-exposure.sqlite")
    try:
        seed_source(
            connection,
            [
                ("VALUED", "FIXED_PRICE_FORWARD", "BUY"),
                ("UNSUPPORTED", "FLOATING_PRICE", "SELL"),
            ],
        )
        summary = run_exposure(connection, RUN_ID, make_config())

        assert summary.coverage_status == "PARTIAL"
        assert summary.valued_contract_count == 1
        assert summary.unsupported_contract_count == 1
        assert summary.net_mwh == 5.0
        assert summary.net_value_eur == 100.0
        assert summary.net_value_chf == 95.0
        row = connection.execute(
            """
            SELECT outcome_status, sell_quantity_mwh, net_mwh,
                   net_value_eur, blocking_reason
            FROM contract_exposures
            WHERE contract_id = 'CONTRACT-002'
            """
        ).fetchone()
        assert row == (
            "UNSUPPORTED",
            5.0,
            -5.0,
            None,
            "Test unsupported",
        )
    finally:
        connection.close()


def test_blocked_valuation_persists_failed_coverage_and_control_evidence(tmp_path):
    connection = create_database(tmp_path / "failed-exposure.sqlite")
    try:
        seed_source(connection, [("BLOCKED", "FIXED_PRICE_FORWARD", "BUY")])
        summary = run_exposure(connection, RUN_ID, make_config())

        assert summary.coverage_status == "FAILED"
        assert summary.blocked_contract_count == 1
        assert not summary.is_reconciled
        assert summary.blocking_control_count > 0
        assert connection.execute(
            """
            SELECT severity, status
            FROM exposure_control_results
            WHERE run_id = ? AND control_name = 'valuation_outcome_consistency'
            """,
            (RUN_ID,),
        ).fetchone() == ("BLOCKING", "FAIL")
        assert connection.execute(
            """
            SELECT coverage_status
            FROM exposure_run_summary
            WHERE run_id = ?
            """,
            (RUN_ID,),
        ).fetchone()[0] == "FAILED"
    finally:
        connection.close()


def test_missing_stage4_outcome_fails_closed_and_persists_controls(tmp_path):
    connection = create_database(tmp_path / "missing-outcome.sqlite")
    try:
        seed_source(
            connection,
            [("VALUED", "FIXED_PRICE_FORWARD", "BUY")],
            omit_results=True,
        )
        with pytest.raises(ValueError, match="blocked by controls"):
            run_exposure(connection, RUN_ID, make_config())

        assert connection.execute(
            "SELECT COUNT(*) FROM contract_exposures WHERE run_id = ?",
            (RUN_ID,),
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM exposure_run_summary WHERE run_id = ?",
            (RUN_ID,),
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM exposure_control_results WHERE run_id = ?",
            (RUN_ID,),
        ).fetchone()[0] == 12
    finally:
        connection.close()


def test_duplicate_exposure_execution_is_rejected(tmp_path):
    connection = create_database(tmp_path / "duplicate-exposure.sqlite")
    try:
        seed_source(connection, [("VALUED", "FIXED_PRICE_FORWARD", "BUY")])
        config = make_config()
        run_exposure(connection, RUN_ID, config)

        with pytest.raises(ValueError, match="already exist"):
            run_exposure(connection, RUN_ID, config)
    finally:
        connection.close()
