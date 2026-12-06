import json
import sqlite3

import numpy as np
import pytest

from commodity_analytics.parametric_risk import run_parametric_risk
from commodity_analytics.stage5d_config import load_stage5d_config
from commodity_analytics.stage5e_config import load_stage5e_config
from commodity_analytics.volatility_controls import INPUT_DATASETS, PARAMETRIC_DATASETS
from commodity_analytics.volatility_forecast import _parametric_fingerprint, run_volatility_forecast
from test_pnl_replay import RUN_ID
from test_stage5d_config import CONFIGS
from test_stage5d_integration import ready_database
from test_stage5e_config import STAGE5E_CONFIG
from test_volatility_schema import MIGRATION


@pytest.fixture(scope="module")
def forecast_database(ready_database):
    connection = ready_database
    connection.executescript(MIGRATION.read_text())
    stage5d = load_stage5d_config(*CONFIGS)
    result = run_parametric_risk(connection, "PARAM-5E", RUN_ID, RUN_ID, RUN_ID, RUN_ID, stage5d)
    assert result.run_status == "SUCCESS"
    connection.commit()
    return connection


def test_complete_forecast_and_snapshot(forecast_database):
    connection = forecast_database
    config = load_stage5e_config(STAGE5E_CONFIG, *CONFIGS)
    sample = connection.execute("""SELECT covariance FROM parametric_factor_covariance
        WHERE parametric_run_id = 'PARAM-5E' AND factor_ordinal_1 = 1 AND factor_ordinal_2 = 1""").fetchone()[0]
    connection.execute("""UPDATE parametric_factor_covariance SET covariance = covariance + 0.1
        WHERE parametric_run_id = 'PARAM-5E' AND factor_ordinal_1 = 1 AND factor_ordinal_2 = 1""")
    connection.commit()
    failed = run_volatility_forecast(connection, "VOL-FIRST-BAD", "PARAM-5E", config)
    assert failed.run_status == "FAILED"
    assert connection.execute("""SELECT status FROM volatility_forecast_control_results
        WHERE volatility_run_id = 'VOL-FIRST-BAD' AND control_name = 'factor_identity_reconciliation'""").fetchone() == ("FAIL",)
    connection.execute("""UPDATE parametric_factor_covariance SET covariance = ?
        WHERE parametric_run_id = 'PARAM-5E' AND factor_ordinal_1 = 1 AND factor_ordinal_2 = 1""", (sample,))
    connection.commit()
    original_version = connection.execute("""SELECT source_version FROM parametric_risk_inputs
        WHERE parametric_run_id = 'PARAM-5E' AND dataset_name = 'calendar'""").fetchone()[0]
    connection.execute("""UPDATE parametric_risk_inputs SET source_version = 'altered'
        WHERE parametric_run_id = 'PARAM-5E' AND dataset_name = 'calendar'""")
    connection.commit()
    failed_metadata = run_volatility_forecast(connection, "VOL-FIRST-META", "PARAM-5E", config)
    assert failed_metadata.run_status == "FAILED"
    assert connection.execute("""SELECT status FROM volatility_forecast_control_results
        WHERE volatility_run_id = 'VOL-FIRST-META' AND control_name = 'input_provenance_integrity'""").fetchone() == ("FAIL",)
    connection.execute("""UPDATE parametric_risk_inputs SET source_version = ?
        WHERE parametric_run_id = 'PARAM-5E' AND dataset_name = 'calendar'""", (original_version,))
    connection.commit()
    original_fingerprints = {
        name: _parametric_fingerprint(connection, name, "PARAM-5E") for name in PARAMETRIC_DATASETS
    }
    original = connection.execute(
        "SELECT * FROM parametric_var_es WHERE parametric_run_id = 'PARAM-5E' ORDER BY aggregation_level, aggregation_key, currency, confidence_level"
    ).fetchall()
    result = run_volatility_forecast(connection, "VOL-1", "PARAM-5E", config)
    assert result.run_status == "SUCCESS"
    assert result.coverage_status == "PARTIAL"
    row = connection.execute("""SELECT input_count, weight_count, factor_count, covariance_count,
        group_count, result_count, control_count, failed_control_count, counts_reconcile,
        forecast_as_of_date, forecast_horizon, forecast_horizon_unit, decay_lambda
        FROM volatility_forecast_run_reconciliation WHERE volatility_run_id = 'VOL-1'""").fetchone()
    assert row == (36, 782, 97, 4753, 18, 36, 14, 0, 1, "2025-12-31", 1, "BUSINESS_DAY", 0.94)
    datasets = connection.execute("SELECT dataset_name FROM volatility_forecast_inputs WHERE volatility_run_id = 'VOL-1'").fetchall()
    assert {row[0] for row in datasets} == set(INPUT_DATASETS)
    assert connection.execute("""SELECT COUNT(*) FROM volatility_forecast_group_reporting
        WHERE volatility_run_id = 'VOL-1' AND coverage_status = 'UNSUPPORTED_ACTIVE'
        AND forecast_volatility IS NULL AND sample_volatility IS NULL""").fetchone()[0] > 0
    assert connection.execute("""SELECT COUNT(*) FROM volatility_forecast_group_reporting
        WHERE volatility_run_id = 'VOL-1' AND coverage_status = 'PARTIALLY_MEASURED'
        AND forecast_volatility IS NOT NULL""").fetchone()[0] > 0
    assert connection.execute("""SELECT COUNT(*) FROM volatility_forecast_group_reporting
        WHERE volatility_run_id = 'VOL-1' AND coverage_status = 'EXCLUDED_INACTIVE'
        AND forecast_volatility = 0 AND sample_volatility = 0""").fetchone()[0] > 0
    persisted_weights = [row[0] for row in connection.execute("""SELECT weight FROM volatility_forecast_weights
        WHERE volatility_run_id = 'VOL-1' ORDER BY scenario_index""")]
    assert sum(persisted_weights) == pytest.approx(1.0, abs=1e-12)
    assert all(older < newer for older, newer in zip(persisted_weights, persisted_weights[1:]))
    scenarios = connection.execute("""SELECT factor_returns_json, fx_return FROM pnl_scenarios
        WHERE run_id = ? ORDER BY scenario_index""", (RUN_ID,)).fetchall()
    observed = np.array([(json.loads(factors)["APN:1"], fx) for factors, fx in scenarios])
    weights = (1 - 0.94) * 0.94 ** np.arange(781, -1, -1) / (1 - 0.94**782)
    expected = (observed * weights[:, None]).T @ observed
    forecast = connection.execute("""SELECT forecast_covariance FROM volatility_forecast_covariance
        WHERE volatility_run_id = 'VOL-1' AND (factor_ordinal_1, factor_ordinal_2)
        IN ((1,1), (1,97), (97,97)) ORDER BY factor_ordinal_1, factor_ordinal_2""").fetchall()
    assert [row[0] for row in forecast] == pytest.approx([expected[0, 0], expected[0, 1], expected[1, 1]])
    expected_group = float(np.array([380.0, 71.25]) @ expected @ np.array([380.0, 71.25]))
    variance = connection.execute("""SELECT forecast_variance FROM volatility_forecast_group_reporting
        WHERE volatility_run_id = 'VOL-1' AND aggregation_level = 'PORTFOLIO' AND currency = 'CHF'""").fetchone()[0]
    assert variance == pytest.approx(expected_group)
    assert connection.execute(
        "SELECT * FROM parametric_var_es WHERE parametric_run_id = 'PARAM-5E' ORDER BY aggregation_level, aggregation_key, currency, confidence_level"
    ).fetchall() == original
    assert {name: _parametric_fingerprint(connection, name, "PARAM-5E")
            for name in PARAMETRIC_DATASETS} == original_fingerprints
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        connection.execute("UPDATE volatility_forecast_factors SET forecast_volatility = 0 WHERE volatility_run_id = 'VOL-1'")
    connection.rollback()
    with pytest.raises(ValueError, match="Duplicate"):
        run_volatility_forecast(connection, "VOL-DUP", "PARAM-5E", config)


def test_unsupported_group_sql_constraint_rejects_zero(forecast_database):
    connection = forecast_database
    connection.execute("SAVEPOINT coverage_constraint")
    try:
        connection.execute("""INSERT INTO volatility_forecast_run_summary (
            volatility_run_id, requested_parametric_run_id, parametric_run_id,
            valuation_run_id, exposure_run_id, replay_run_id, historical_risk_run_id,
            configuration_version, configuration_hash, configuration_snapshot, decay_lambda,
            forecast_method, forecast_as_of_date, forecast_horizon, forecast_horizon_unit,
            rerun_version, rerun_reason, run_status, started_at
        ) SELECT 'VOL-CONSTRAINT', requested_parametric_run_id, parametric_run_id,
            valuation_run_id, exposure_run_id, replay_run_id, historical_risk_run_id,
            configuration_version, configuration_hash, configuration_snapshot, decay_lambda,
            forecast_method, forecast_as_of_date, forecast_horizon, forecast_horizon_unit,
            1, 'constraint test', 'RUNNING', started_at
          FROM volatility_forecast_run_summary WHERE volatility_run_id = 'VOL-1'""")
        connection.execute("""INSERT INTO volatility_forecast_group_coverage
            SELECT 'VOL-CONSTRAINT', parametric_run_id, aggregation_level, aggregation_key,
                coverage_status, coverage_policy_version, member_contract_count, active_risk_bearing_count,
                valued_active_count, unsupported_active_count, blocked_active_count,
                excluded_inactive_count, out_of_scope_valued_count
            FROM volatility_forecast_group_coverage
            WHERE volatility_run_id = 'VOL-1' AND coverage_status = 'UNSUPPORTED_ACTIVE' LIMIT 1""")
        with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
            connection.execute("""INSERT INTO volatility_forecast_group_volatility
                SELECT volatility_run_id, aggregation_level, aggregation_key, coverage_status,
                    'EUR', 0, 0, 0, 0 FROM volatility_forecast_group_coverage
                WHERE volatility_run_id = 'VOL-CONSTRAINT'""")
    finally:
        connection.execute("ROLLBACK TO SAVEPOINT coverage_constraint")
        connection.execute("RELEASE SAVEPOINT coverage_constraint")


def test_changed_stage5d_is_blocked_then_failed_key_can_be_retried(forecast_database):
    connection = forecast_database
    config = load_stage5e_config(STAGE5E_CONFIG, *CONFIGS)
    original = connection.execute("""SELECT covariance FROM parametric_factor_covariance
        WHERE parametric_run_id = 'PARAM-5E' AND factor_ordinal_1 = 1 AND factor_ordinal_2 = 1""").fetchone()[0]
    connection.execute("""UPDATE parametric_factor_covariance SET covariance = covariance + 0.1
        WHERE parametric_run_id = 'PARAM-5E' AND factor_ordinal_1 = 1 AND factor_ordinal_2 = 1""")
    connection.commit()
    assert connection.execute("""SELECT sample_covariance FROM volatility_forecast_covariance_reporting
        WHERE volatility_run_id = 'VOL-1' AND factor_ordinal_1 = 1 AND factor_ordinal_2 = 1""").fetchone()[0] == original
    failed = run_volatility_forecast(connection, "VOL-BAD", "PARAM-5E", config,
                                     rerun_version=1, rerun_reason="reproducibility check")
    assert failed.run_status == "FAILED"
    assert connection.execute("""SELECT status FROM volatility_forecast_control_results
        WHERE volatility_run_id = 'VOL-BAD' AND control_name = 'input_provenance_integrity'""").fetchone() == ("FAIL",)
    assert connection.execute("""SELECT COUNT(*) FROM volatility_forecast_covariance
        WHERE volatility_run_id = 'VOL-BAD'""").fetchone() == (0,)
    connection.execute("""UPDATE parametric_factor_covariance SET covariance = ?
        WHERE parametric_run_id = 'PARAM-5E' AND factor_ordinal_1 = 1 AND factor_ordinal_2 = 1""", (original,))
    connection.commit()
    retry = run_volatility_forecast(connection, "VOL-RETRY", "PARAM-5E", config,
                                    rerun_version=1, rerun_reason="reproducibility check")
    assert retry.run_status == "SUCCESS"
    first = connection.execute("""SELECT forecast_variance, forecast_volatility
        FROM volatility_forecast_group_volatility WHERE volatility_run_id = 'VOL-1'
        ORDER BY aggregation_level, aggregation_key, currency""").fetchall()
    second = connection.execute("""SELECT forecast_variance, forecast_volatility
        FROM volatility_forecast_group_volatility WHERE volatility_run_id = 'VOL-RETRY'
        ORDER BY aggregation_level, aggregation_key, currency""").fetchall()
    assert first == second


def test_missing_parametric_run_fails_without_results(forecast_database):
    config = load_stage5e_config(STAGE5E_CONFIG, *CONFIGS)
    result = run_volatility_forecast(forecast_database, "VOL-MISSING", "MISSING", config)
    assert result.run_status == "FAILED"
    assert forecast_database.execute("""SELECT input_count, result_count, counts_reconcile
        FROM volatility_forecast_run_reconciliation WHERE volatility_run_id = 'VOL-MISSING'""").fetchone() == (36, 0, 1)


def test_autocommit_connection_still_commits_failure_evidence(forecast_database):
    database_path = forecast_database.execute("PRAGMA database_list").fetchone()[2]
    connection = sqlite3.connect(database_path, autocommit=True)
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        config = load_stage5e_config(STAGE5E_CONFIG, *CONFIGS)
        result = run_volatility_forecast(connection, "VOL-AUTOCOMMIT", "MISSING-AUTO", config)
        assert result.run_status == "FAILED"
        assert not connection.in_transaction
        assert forecast_database.execute("""SELECT run_status FROM volatility_forecast_run_summary
            WHERE volatility_run_id = 'VOL-AUTOCOMMIT'""").fetchone() == ("FAILED",)
    finally:
        connection.close()
