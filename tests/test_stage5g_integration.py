from datetime import datetime, timezone
from pathlib import Path
import sqlite3

import pytest

from commodity_analytics.parametric_risk import run_parametric_risk
from commodity_analytics.stage5d_config import load_stage5d_config
from commodity_analytics.stage5g_config import load_stage5g_config
from commodity_analytics.stress_scenario_analysis import run_stress_scenario_analysis
from test_stage5d_config import CONFIGS
from test_stage5d_integration import RUN_ID, ready_database


ROOT = Path(__file__).resolve().parents[1]
STAGE5G_CONFIG = ROOT / "config" / "stage5g.toml"
STAGE5G_MIGRATION = ROOT / "sql" / "sqlite" / "013_stress_scenario_analysis.sql"


@pytest.fixture(scope="module")
def stress_database(ready_database):
    connection = ready_database
    connection.executescript(STAGE5G_MIGRATION.read_text(encoding="utf-8"))
    stage5d = load_stage5d_config(*CONFIGS)
    source = run_parametric_risk(
        connection, "PARAM-5G", RUN_ID, RUN_ID, RUN_ID, RUN_ID, stage5d,
    )
    assert source.run_status == "SUCCESS"
    return connection


def _config():
    return load_stage5g_config(STAGE5G_CONFIG, *CONFIGS)


def test_successful_run_persists_scenarios_coverage_and_interactions(stress_database):
    connection = stress_database
    result = run_stress_scenario_analysis(connection, "STRESS-1", "PARAM-5G", _config())
    controls = connection.execute(
        """SELECT control_name, status, observed_value FROM stress_scenario_control_results
           WHERE stress_scenario_run_id = 'STRESS-1' AND status = 'FAIL' AND
                 observed_value <> 'not evaluated because an earlier control failed'
           ORDER BY control_name"""
    ).fetchall()
    assert (result.run_status, result.coverage_status, result.is_reconciled) == (
        "SUCCESS", "PARTIAL", True,
    ), controls
    counts = connection.execute(
        """SELECT input_count, definition_count, observed_factor_shock_count,
                  observed_group_count, observed_result_count, observed_aggregation_count,
                  control_count, failed_blocking_count, counts_reconcile
           FROM stress_scenario_run_reconciliation
           WHERE stress_scenario_run_id = 'STRESS-1'"""
    ).fetchone()
    assert counts == (36, 8, 776, 18, 288, 80, 13, 0, 1)
    assert connection.execute(
        """SELECT COUNT(*) FROM stress_scenario_pnl_results
           WHERE stress_scenario_run_id = 'STRESS-1'
             AND coverage_status = 'UNSUPPORTED_ACTIVE'
             AND stressed_pnl IS NULL AND stress_loss IS NULL
             AND result_fingerprint IS NULL"""
    ).fetchone()[0] > 0
    assert connection.execute(
        """SELECT COUNT(*) FROM stress_scenario_control_results
           WHERE stress_scenario_run_id = 'STRESS-1'
             AND severity = 'BLOCKING' AND status = 'PASS'"""
    ).fetchone()[0] == 13
    components = connection.execute(
        """SELECT base_exposure, commodity_pnl, fx_pnl, commodity_fx_interaction_pnl,
                  stressed_pnl, stress_loss
           FROM stress_scenario_pnl_results
           WHERE stress_scenario_run_id = 'STRESS-1'
             AND scenario_id = 'COMBINED_ENERGY_DOWN_CHF_STRENGTH'
             AND aggregation_level = 'PORTFOLIO'
             AND currency = 'CHF'"""
    ).fetchone()
    base, commodity, fx, interaction, pnl, loss = components
    assert interaction != 0
    assert pnl == pytest.approx(commodity + fx + interaction)
    assert loss == pytest.approx(-pnl)
    assert connection.execute(
        """SELECT COUNT(*) FROM stress_scenario_aggregation_reconciliation
           WHERE stress_scenario_run_id = 'STRESS-1'
             AND reconciliation_status = 'PASS' AND absolute_residual <= tolerance"""
    ).fetchone()[0] == 80
    assert base is not None


def test_successful_rerun_is_deterministic_and_execution_keys_are_unique(stress_database):
    connection = stress_database
    rerun = run_stress_scenario_analysis(
        connection, "STRESS-2", "PARAM-5G", _config(),
        rerun_version=1, rerun_reason="deterministic rerun check",
    )
    assert rerun.run_status == "SUCCESS"
    fingerprints = connection.execute(
        """SELECT catalog_fingerprint, complete_run_fingerprint
           FROM stress_scenario_run_summary WHERE stress_scenario_run_id IN ('STRESS-1', 'STRESS-2')
           ORDER BY stress_scenario_run_id"""
    ).fetchall()
    assert fingerprints[0] == fingerprints[1]
    results = connection.execute(
        """SELECT scenario_id, aggregation_level, aggregation_key, currency,
                  stressed_pnl, result_fingerprint
           FROM stress_scenario_pnl_results
           WHERE stress_scenario_run_id = 'STRESS-1'
           ORDER BY scenario_id, aggregation_level, aggregation_key, currency"""
    ).fetchall()
    rerun_results = connection.execute(
        """SELECT scenario_id, aggregation_level, aggregation_key, currency,
                  stressed_pnl, result_fingerprint
           FROM stress_scenario_pnl_results
           WHERE stress_scenario_run_id = 'STRESS-2'
           ORDER BY scenario_id, aggregation_level, aggregation_key, currency"""
    ).fetchall()
    assert results == rerun_results
    with pytest.raises(ValueError, match="expected rerun_version 2"):
        run_stress_scenario_analysis(
            connection, "STRESS-DUP", "PARAM-5G", _config(),
            rerun_version=1, rerun_reason="duplicate successful key",
        )


def test_failed_preflight_retains_provenance_and_no_calculation_outputs(stress_database):
    connection = stress_database
    result = run_stress_scenario_analysis(
        connection, "STRESS-MISSING", "NO-PARAMETRIC-RUN", _config(),
    )
    assert result.run_status == "FAILED"
    row = connection.execute(
        """SELECT input_count, definition_count, observed_factor_shock_count,
                  observed_group_count, observed_result_count, observed_aggregation_count,
                  control_count, counts_reconcile
           FROM stress_scenario_run_reconciliation
           WHERE stress_scenario_run_id = 'STRESS-MISSING'"""
    ).fetchone()
    assert row == (36, 0, 0, 0, 0, 0, 13, 1)
    assert connection.execute(
        """SELECT COUNT(*) FROM stress_scenario_inputs
           WHERE stress_scenario_run_id = 'STRESS-MISSING'
             AND presence_status = 'NOT_EVALUATED'
             AND record_count IS NULL AND content_fingerprint IS NULL"""
    ).fetchone()[0] == 36


def test_changed_stage5d_input_blocks_publication_and_preserves_stage5d(stress_database):
    connection = stress_database
    date, price = connection.execute(
        """SELECT valuation_date, forward_price_eur_mwh FROM forward_curves
           WHERE valuation_date = (SELECT valuation_date FROM parametric_risk_run_summary
                                   WHERE parametric_run_id = 'PARAM-5G')
             AND market_id = 'APN' AND curve_rank = 1"""
    ).fetchone()
    month = connection.execute(
        """SELECT delivery_month FROM forward_curves
           WHERE valuation_date = ? AND market_id = 'APN' AND curve_rank = 1""",
        (date,),
    ).fetchone()[0]
    original_sensitivity = connection.execute(
        """SELECT coefficient_eur FROM parametric_group_sensitivities
           WHERE parametric_run_id = 'PARAM-5G' AND aggregation_level = 'PORTFOLIO'
             AND factor_id = 'APN:1'"""
    ).fetchone()[0]
    connection.execute(
        """UPDATE forward_curves SET forward_price_eur_mwh = ?
           WHERE valuation_date = ? AND market_id = 'APN'
             AND delivery_month = ?""",
        (price + 1.0, date, month),
    )
    connection.commit()
    try:
        failed = run_stress_scenario_analysis(
            connection, "STRESS-CHANGED", "PARAM-5G", _config(),
            rerun_version=2, rerun_reason="source fingerprint change check",
        )
        assert failed.run_status == "FAILED"
        assert connection.execute(
            """SELECT status FROM stress_scenario_control_results
               WHERE stress_scenario_run_id = 'STRESS-CHANGED'
                 AND control_name = 'input_provenance_integrity'"""
        ).fetchone() == ("FAIL",)
        assert connection.execute(
            """SELECT COUNT(*) FROM stress_scenario_pnl_results
               WHERE stress_scenario_run_id = 'STRESS-CHANGED'"""
        ).fetchone()[0] == 0
    finally:
        connection.execute(
            """UPDATE forward_curves SET forward_price_eur_mwh = ?
               WHERE valuation_date = ? AND market_id = 'APN' AND delivery_month = ?""",
            (price, date, month),
        )
        connection.commit()
    assert connection.execute(
        """SELECT coefficient_eur FROM parametric_group_sensitivities
           WHERE parametric_run_id = 'PARAM-5G' AND aggregation_level = 'PORTFOLIO'
             AND factor_id = 'APN:1'"""
    ).fetchone()[0] == original_sensitivity


def test_successful_result_rows_are_immutable(stress_database):
    key = stress_database.execute(
        """SELECT scenario_id, aggregation_level, aggregation_key, currency
           FROM stress_scenario_pnl_results WHERE stress_scenario_run_id = 'STRESS-1'
           LIMIT 1"""
    ).fetchone()
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        stress_database.execute(
            """UPDATE stress_scenario_pnl_results SET stressed_pnl = 0
               WHERE stress_scenario_run_id = 'STRESS-1' AND scenario_id = ?
                 AND aggregation_level = ? AND aggregation_key = ? AND currency = ?""",
            key,
        )
