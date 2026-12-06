import pytest

from commodity_analytics.monte_carlo_controls import STAGE5E_DATASETS
from commodity_analytics.monte_carlo_risk import _table_fingerprint, run_monte_carlo_risk
from commodity_analytics.stage5e_config import load_stage5e_config
from commodity_analytics.stage5f_config import load_stage5f_config
from commodity_analytics.volatility_forecast import run_volatility_forecast
from commodity_analytics.volatility_controls import PARAMETRIC_DATASETS
from test_stage5d_config import CONFIGS
from test_stage5d_integration import ready_database
from test_stage5e_config import STAGE5E_CONFIG
from test_stage5e_integration import forecast_database
from test_monte_carlo_schema import STAGE5F_MIGRATION
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STAGE5F_CONFIG = ROOT / "config" / "stage5f.toml"


@pytest.fixture(scope="module")
def monte_carlo_database(forecast_database):
    connection = forecast_database
    connection.executescript(STAGE5F_MIGRATION.read_text(encoding="utf-8"))
    stage5e_config = load_stage5e_config(STAGE5E_CONFIG, *CONFIGS)
    forecast = run_volatility_forecast(connection, "VOL-5F", "PARAM-5E", stage5e_config)
    assert forecast.run_status == "SUCCESS"
    return connection


def test_successful_run_persists_all_outputs_and_coverage(monte_carlo_database):
    connection = monte_carlo_database
    config = load_stage5f_config(STAGE5F_CONFIG, STAGE5E_CONFIG, *CONFIGS)
    upstream_before = {
        **{
            table: _table_fingerprint(connection, table, "parametric_run_id", "PARAM-5E")
            for table in PARAMETRIC_DATASETS
        },
        **{
            table: _table_fingerprint(connection, table, "volatility_run_id", "VOL-5F")
            for table in STAGE5E_DATASETS
        },
    }
    result = run_monte_carlo_risk(connection, "MC-1", "VOL-5F", config)
    assert result.run_status == "SUCCESS"
    assert result.coverage_status == "PARTIAL"
    counts = connection.execute(
        """SELECT input_count, loading_count, eigenvalue_count, group_count, result_count,
                  batch_count, aggregation_count, control_count, failed_blocking_count,
                  warning_count, counts_reconcile
           FROM monte_carlo_risk_run_reconciliation WHERE monte_carlo_run_id = 'MC-1'"""
    ).fetchone()
    assert counts == (44, 9409, 97, 18, 72, 720, 10, 15, 0, result.warning_control_count, 1)
    assert connection.execute(
        """SELECT COUNT(*) FROM monte_carlo_var_es
           WHERE monte_carlo_run_id = 'MC-1' AND coverage_status = 'UNSUPPORTED_ACTIVE'
             AND value_at_risk_loss IS NULL AND pnl_stream_fingerprint IS NULL"""
    ).fetchone()[0] > 0
    assert connection.execute(
        """SELECT COUNT(*) FROM monte_carlo_risk_batch_diagnostics
           WHERE monte_carlo_run_id = 'MC-1' AND coverage_status = 'UNSUPPORTED_ACTIVE'
             AND pnl_mean IS NULL AND pnl_stream_fingerprint IS NULL"""
    ).fetchone()[0] > 0
    assert connection.execute(
        """SELECT COUNT(*) FROM monte_carlo_risk_control_results
           WHERE monte_carlo_run_id = 'MC-1' AND severity = 'BLOCKING' AND status = 'PASS'"""
    ).fetchone()[0] == 14
    source_before = connection.execute(
        """SELECT content_fingerprint FROM parametric_risk_inputs
           WHERE parametric_run_id = 'PARAM-5E' AND dataset_name = 'calendar'"""
    ).fetchone()
    assert source_before is not None
    assert connection.execute(
        """SELECT COUNT(*) FROM monte_carlo_risk_inputs
           WHERE monte_carlo_run_id = 'MC-1' AND presence_status = 'PRESENT'"""
    ).fetchone()[0] == 44
    upstream_after = {
        **{
            table: _table_fingerprint(connection, table, "parametric_run_id", "PARAM-5E")
            for table in PARAMETRIC_DATASETS
        },
        **{
            table: _table_fingerprint(connection, table, "volatility_run_id", "VOL-5F")
            for table in STAGE5E_DATASETS
        },
    }
    assert upstream_after == upstream_before


def test_same_seed_reproduces_successful_rerun(monte_carlo_database):
    connection = monte_carlo_database
    config = load_stage5f_config(STAGE5F_CONFIG, STAGE5E_CONFIG, *CONFIGS)
    result = run_monte_carlo_risk(
        connection, "MC-2", "VOL-5F", config, rerun_version=1, rerun_reason="seed reproducibility",
    )
    assert result.run_status == "SUCCESS"
    first = connection.execute(
        """SELECT factor_return_fingerprint, adjusted_covariance_fingerprint,
                  complete_run_fingerprint FROM monte_carlo_risk_run_summary
           WHERE monte_carlo_run_id = 'MC-1'"""
    ).fetchone()
    second = connection.execute(
        """SELECT factor_return_fingerprint, adjusted_covariance_fingerprint,
                  complete_run_fingerprint FROM monte_carlo_risk_run_summary
           WHERE monte_carlo_run_id = 'MC-2'"""
    ).fetchone()
    assert first == second
    with pytest.raises(ValueError, match="expected rerun_version 2"):
        run_monte_carlo_risk(connection, "MC-DUP", "VOL-5F", config, rerun_version=1,
                             rerun_reason="duplicate successful key")


def test_missing_source_retains_all_provenance_and_no_outputs(monte_carlo_database):
    connection = monte_carlo_database
    config = load_stage5f_config(STAGE5F_CONFIG, STAGE5E_CONFIG, *CONFIGS)
    result = run_monte_carlo_risk(connection, "MC-MISSING", "NO-VOLATILITY-RUN", config)
    assert result.run_status == "FAILED"
    row = connection.execute(
        """SELECT input_count, loading_count, eigenvalue_count, group_count, result_count,
                  batch_count, aggregation_count, control_count, counts_reconcile
           FROM monte_carlo_risk_run_reconciliation WHERE monte_carlo_run_id = 'MC-MISSING'"""
    ).fetchone()
    assert row == (44, 0, 0, 0, 0, 0, 0, 15, 1)
    assert connection.execute(
        """SELECT COUNT(*) FROM monte_carlo_risk_inputs
           WHERE monte_carlo_run_id = 'MC-MISSING'
             AND presence_status IN ('MISSING', 'NOT_EVALUATED')
             AND record_count IS NULL AND content_fingerprint IS NULL"""
    ).fetchone()[0] == 44
