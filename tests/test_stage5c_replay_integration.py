from datetime import date, datetime, timedelta, timezone

from commodity_analytics.historical_risk import run_historical_risk
from commodity_analytics.stage5c_config import load_stage5c_config
from test_pnl_replay import (
    ROOT,
    RUN_ID as PNL_RUN_ID,
    create_database as create_stage5b_database,
    make_test_config,
    seed_base_data,
)
from commodity_analytics.pnl_replay import run_pnl_replay


def create_database(path):
    connection = create_stage5b_database(path)
    connection.executescript(
        (ROOT / "sql" / "sqlite" / "008_historical_var_es.sql").read_text(
            encoding="utf-8"
        )
    )
    connection.executescript(
        (ROOT / "sql" / "sqlite" / "009_historical_risk_group_coverage.sql").read_text(
            encoding="utf-8"
        )
    )
    return connection


def _stage5c_test_config():
    return load_stage5c_config(
        ROOT / "config" / "stage5c.toml",
        ROOT / "config" / "stage5b.toml",
        ROOT / "config" / "stage5.toml",
        ROOT / "config" / "stage4_2.toml",
        ROOT / "config" / "stage4.toml",
        ROOT / "config" / "stage3.toml",
        ROOT / "config" / "stage2a.toml",
        ROOT / "config" / "seeds.toml",
    )


def _seed_replay(connection):
    seed_base_data(connection)
    run_pnl_replay(
        connection,
        PNL_RUN_ID,
        make_test_config(),
        datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def _expand_stage5b_run_to_configured_window(connection):
    """Build a full persisted scenario panel from the one-day replay fixture."""
    scenario_dates = []
    current = date(2023, 1, 1)
    window_end = date(2025, 12, 31)
    while current <= window_end:
        if current.weekday() < 5:
            scenario_dates.append(current)
        current += timedelta(days=1)
    assert len(scenario_dates) == 783

    connection.executemany(
        """
        INSERT OR IGNORE INTO calendar (
            calendar_date, year, month, day, day_of_week, is_weekday,
            is_business_day, calendar_version
        ) VALUES (?, ?, ?, ?, ?, 1, 1, 'stage5c-test')
        """,
        [
            (
                day.isoformat(),
                day.year,
                day.month,
                day.day,
                day.weekday() + 1,
            )
            for day in scenario_dates
        ],
    )
    contract_result = connection.execute(
        """
        SELECT contract_id, outcome_status
        FROM contract_pnl_results
        WHERE run_id = ? AND scenario_index = 1
        """,
        (PNL_RUN_ID,),
    ).fetchone()
    assert contract_result is not None
    contract_id, outcome_status = contract_result

    groups = [
        ("PORTFOLIO", "PORT-SYN-CHF-001", None),
        ("BOOK", "BOOK-STRATEGIC-FORWARD", None),
        ("BOOK", "BOOK-TACTICAL-TRADING", None),
        ("BOOK", "BOOK-STRUCTURED-OPTIONALITY", None),
        ("BOOK", "BOOK-BASIS-CROSS-MARKET", None),
        ("BOOK", "BOOK-HEDGE", None),
        ("COMMODITY", "POWER", "POWER"),
        ("COMMODITY", "GAS", "GAS"),
        ("MARKET", "APN", "POWER"),
        ("MARKET", "APS", "POWER"),
        ("MARKET", "HGG", "GAS"),
        ("MARKET", "AGH", "GAS"),
        ("DIRECTION", "BUY", None),
        ("DIRECTION", "SELL", None),
        ("CONTRACT_STATUS", "OPEN", None),
        ("CONTRACT_STATUS", "SETTLED", None),
        ("CONTRACT_STATUS", "EXPIRED", None),
        ("CONTRACT_STATUS", "TERMINATED", None),
    ]
    assert len(groups) == 18

    connection.execute(
        "DELETE FROM pnl_scenarios WHERE run_id = ?",
        (PNL_RUN_ID,),
    )
    scenario_rows = []
    contract_rows = []
    aggregation_rows = []
    for index, (previous_day, scenario_day) in enumerate(
        zip(scenario_dates, scenario_dates[1:], strict=False),
        start=1,
    ):
        pnl_eur = float((index % 31) - 15)
        pnl_chf = pnl_eur * 1.1
        scenario_rows.append(
            (
                PNL_RUN_ID,
                index,
                previous_day.isoformat(),
                scenario_day.isoformat(),
                0.0,
                "{}",
                96,
                1,
                len(groups),
                1,
            )
        )
        contract_rows.append(
            (
                PNL_RUN_ID,
                index,
                contract_id,
                outcome_status,
                pnl_eur,
                pnl_chf,
                None,
            )
        )
        aggregation_rows.extend(
            (
                PNL_RUN_ID,
                index,
                level,
                key,
                commodity,
                1,
                1,
                0,
                0,
                0,
                pnl_eur,
                pnl_chf,
            )
            for level, key, commodity in groups
        )
    connection.executemany(
        """
        INSERT INTO pnl_scenarios (
            run_id, scenario_index, previous_date, scenario_date, fx_return,
            factor_returns_json, factor_return_count, contract_result_count,
            aggregation_count, is_reconciled
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        scenario_rows,
    )
    connection.executemany(
        """
        INSERT INTO contract_pnl_results (
            run_id, scenario_index, contract_id, outcome_status,
            pnl_eur, pnl_chf, reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        contract_rows,
    )
    connection.executemany(
        """
        INSERT INTO pnl_aggregations (
            run_id, scenario_index, aggregation_level, aggregation_key,
            commodity, contract_count, valued_contract_count,
            excluded_contract_count, unsupported_contract_count,
            blocked_contract_count, pnl_eur, pnl_chf
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        aggregation_rows,
    )
    connection.execute(
        """
        UPDATE pnl_run_summary
        SET historical_start_date = '2023-01-01',
            historical_end_date = '2025-12-31',
            scenario_count = 782,
            contract_result_count = 782,
            aggregation_count = 782 * 18
        WHERE run_id = ?
        """,
        (PNL_RUN_ID,),
    )
    connection.execute(
        """
        UPDATE pnl_run_inputs
        SET start_date = CASE
                WHEN dataset_name IN (
                    'VALUATION_CONTRACT_RESULTS',
                    'VALUATION_DELIVERY_RESULTS',
                    'STAGE5A_CONTRACT_EXPOSURES'
                ) THEN '2025-12-31'
                ELSE '2023-01-01'
            END,
            end_date = CASE
                WHEN dataset_name IN (
                    'VALUATION_CONTRACT_RESULTS',
                    'VALUATION_DELIVERY_RESULTS',
                    'STAGE5A_CONTRACT_EXPOSURES'
                ) THEN '2025-12-31'
                ELSE '2025-12-31'
            END
        WHERE run_id = ?
        """,
        (PNL_RUN_ID,),
    )


def test_historical_risk_consumes_reconciled_pnl_replay(tmp_path):
    connection = create_database(tmp_path / "stage5c-integration.sqlite")
    try:
        _seed_replay(connection)
        _expand_stage5b_run_to_configured_window(connection)

        summary = run_historical_risk(
            connection,
            PNL_RUN_ID,
            _stage5c_test_config(),
            datetime(2026, 1, 2, tzinfo=timezone.utc),
        )

        assert summary.coverage_status == "FULL"
        assert summary.scenario_count == 782
        assert summary.aggregation_group_count == 18
        assert summary.result_count == 72
        assert summary.input_count == 2
        assert summary.control_count == 10
        assert summary.blocking_control_count == 0
        assert summary.is_reconciled
        assert connection.execute(
            """
            SELECT COUNT(*) FROM historical_var_es WHERE run_id = ?
            """,
            (PNL_RUN_ID,),
        ).fetchone()[0] == 72
        assert connection.execute(
            """
            SELECT COUNT(*) FROM historical_var_es_reporting WHERE run_id = ?
            """,
            (PNL_RUN_ID,),
        ).fetchone()[0] == 72
        assert connection.execute(
            """
            SELECT COUNT(*) FROM historical_risk_group_coverage
            WHERE run_id = ? AND coverage_status = 'FULLY_MEASURED'
            """,
            (PNL_RUN_ID,),
        ).fetchone()[0] == 18
        assert connection.execute(
            """
            SELECT COUNT(*) FROM historical_risk_control_results
            WHERE run_id = ? AND status = 'PASS'
            """,
            (PNL_RUN_ID,),
        ).fetchone()[0] == 10
        assert connection.execute(
            """
            SELECT is_reconciled
            FROM historical_risk_run_reconciliation
            WHERE run_id = ?
            """,
            (PNL_RUN_ID,),
        ).fetchone()[0] == 1
        assert connection.execute(
            """
            SELECT is_reconciled
            FROM historical_risk_group_coverage_reconciliation
            WHERE run_id = ?
            """,
            (PNL_RUN_ID,),
        ).fetchone()[0] == 1
        connection.execute(
            """
            UPDATE historical_risk_group_coverage
            SET coverage_status = 'UNSUPPORTED_ACTIVE',
                active_risk_bearing_count = 1,
                valued_active_count = 0,
                unsupported_active_count = 1,
                blocked_active_count = 0,
                excluded_inactive_count = 0
            WHERE run_id = ? AND aggregation_level = 'PORTFOLIO'
                AND aggregation_key = 'PORT-SYN-CHF-001'
            """,
            (PNL_RUN_ID,),
        )
        unsupported_report = connection.execute(
            """
            SELECT coverage_status, value_at_risk_loss,
                   expected_shortfall_loss
            FROM historical_var_es_reporting
            WHERE run_id = ? AND aggregation_level = 'PORTFOLIO'
                AND aggregation_key = 'PORT-SYN-CHF-001'
                AND currency = 'EUR' AND confidence_level = 0.95
            """,
            (PNL_RUN_ID,),
        ).fetchone()
        assert unsupported_report == ("UNSUPPORTED_ACTIVE", None, None)
        assert connection.execute(
            """
            SELECT COUNT(*) FROM historical_var_es_reporting WHERE run_id = ?
            """,
            (PNL_RUN_ID,),
        ).fetchone()[0] == 72
        tail_count = connection.execute(
            """
            SELECT observation_count, tail_observation_mass
            FROM historical_var_es
            WHERE run_id = ? AND aggregation_level = 'PORTFOLIO'
                AND aggregation_key = 'PORT-SYN-CHF-001'
                AND currency = 'EUR' AND confidence_level = 0.95
            """,
            (PNL_RUN_ID,),
        ).fetchone()
        assert tail_count[0] == 782
        assert abs(tail_count[1] - 39.1) < 1e-10
        stored_results = connection.execute(
            """
            SELECT aggregation_level, aggregation_key, currency,
                   confidence_level, value_at_risk_loss,
                   expected_shortfall_loss
            FROM historical_var_es
            WHERE run_id = ?
            ORDER BY aggregation_level, aggregation_key, currency,
                     confidence_level
            """,
            (PNL_RUN_ID,),
        ).fetchall()
        connection.execute("DROP VIEW historical_risk_group_coverage_reconciliation")
        connection.execute("DROP VIEW historical_var_es_reporting")
        connection.execute("DROP TABLE historical_risk_group_coverage")
        connection.commit()
        connection.executescript(
            (ROOT / "sql" / "sqlite" / "009_historical_risk_group_coverage.sql")
            .read_text(encoding="utf-8")
        )
        assert connection.execute(
            "SELECT COUNT(*) FROM historical_var_es WHERE run_id = ?",
            (PNL_RUN_ID,),
        ).fetchone()[0] == 72
        assert connection.execute(
            "SELECT COUNT(*) FROM historical_risk_group_coverage WHERE run_id = ?",
            (PNL_RUN_ID,),
        ).fetchone()[0] == 18
        assert connection.execute(
            """
            SELECT aggregation_level, aggregation_key, currency,
                   confidence_level, value_at_risk_loss,
                   expected_shortfall_loss
            FROM historical_var_es
            WHERE run_id = ?
            ORDER BY aggregation_level, aggregation_key, currency,
                     confidence_level
            """,
            (PNL_RUN_ID,),
        ).fetchall() == stored_results
    finally:
        connection.close()


def test_historical_risk_blocks_corrupt_stage5b_aggregation(tmp_path):
    connection = create_database(tmp_path / "stage5c-corrupt-pnl.sqlite")
    try:
        _seed_replay(connection)
        _expand_stage5b_run_to_configured_window(connection)
        connection.execute(
            """
            UPDATE pnl_aggregations
            SET pnl_eur = pnl_eur + 1.0
            WHERE run_id = ? AND scenario_index = 1
                AND aggregation_level = 'PORTFOLIO'
            """,
            (PNL_RUN_ID,),
        )

        summary = run_historical_risk(
            connection,
            PNL_RUN_ID,
            _stage5c_test_config(),
        )

        assert summary.coverage_status == "FAILED"
        assert summary.result_count == 0
        assert summary.blocking_control_count > 0
        assert not summary.is_reconciled
        assert connection.execute(
            """
            SELECT COUNT(*) FROM historical_var_es WHERE run_id = ?
            """,
            (PNL_RUN_ID,),
        ).fetchone()[0] == 0
        assert connection.execute(
            """
            SELECT status
            FROM historical_risk_control_results
            WHERE run_id = ? AND control_name = 'stage5b_reconciliation'
            """,
            (PNL_RUN_ID,),
        ).fetchone()[0] == "FAIL"
    finally:
        connection.close()
