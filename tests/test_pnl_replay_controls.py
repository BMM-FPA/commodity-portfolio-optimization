from datetime import datetime, timezone

from commodity_analytics.pnl_controls import collect_pnl_preflight

from test_pnl_replay import RUN_ID, create_database, make_test_config, seed_base_data


def test_preflight_blocks_missing_historical_fx_observation(tmp_path):
    connection = create_database(tmp_path / "pnl-missing-fx.sqlite")
    try:
        seed_base_data(connection)
        connection.execute(
            "DELETE FROM fx_rates WHERE fx_date = '2025-12-30'"
        )

        preflight = collect_pnl_preflight(
            connection,
            RUN_ID,
            make_test_config(),
            datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        controls = {control["control_name"]: control for control in preflight.controls}

        assert controls["fx_observation_integrity"]["status"] == "FAIL"
        assert controls["historical_date_coverage"]["status"] == "PASS"
    finally:
        connection.close()


def test_preflight_blocks_incomplete_curve_rank_coverage(tmp_path):
    connection = create_database(tmp_path / "pnl-missing-curve.sqlite")
    try:
        seed_base_data(connection)
        connection.execute(
            """
            DELETE FROM forward_curves
            WHERE valuation_date = '2025-12-30'
                AND market_id = 'APS'
                AND curve_rank = 24
            """
        )

        preflight = collect_pnl_preflight(
            connection,
            RUN_ID,
            make_test_config(),
            datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        controls = {control["control_name"]: control for control in preflight.controls}

        assert controls["forward_curve_coverage"]["status"] == "FAIL"
    finally:
        connection.close()


def test_preflight_blocks_unreconciled_stage5a_aggregation(tmp_path):
    connection = create_database(tmp_path / "pnl-stage5a-aggregation.sqlite")
    try:
        seed_base_data(connection)
        connection.execute(
            """
            DELETE FROM exposure_aggregations
            WHERE run_id = ? AND aggregation_level = 'PORTFOLIO'
            """,
            (RUN_ID,),
        )

        preflight = collect_pnl_preflight(
            connection,
            RUN_ID,
            make_test_config(),
            datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        controls = {control["control_name"]: control for control in preflight.controls}

        assert controls["contract_delivery_reconciliation"]["status"] == "FAIL"
    finally:
        connection.close()
