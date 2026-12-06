from datetime import datetime, timezone
from dataclasses import replace
import json

import numpy as np
import pytest

from commodity_analytics.calendar import generate_calendar, generate_delivery_months
from commodity_analytics.config import load_stage2a_config
from commodity_analytics.exposure_engine import run_exposure
from commodity_analytics.generate_curves import generate_curves
from commodity_analytics.generate_fx import generate_fx
from commodity_analytics.historical_risk import run_historical_risk
from commodity_analytics.parametric_controls import ControlFailure
from commodity_analytics.parametric_risk import (
    _check_sources, _factor_panel, _replay_checks, _sensitivities, run_parametric_risk,
)
from commodity_analytics.pnl_controls import collect_pnl_preflight
from commodity_analytics.pnl_replay import run_pnl_replay
from commodity_analytics.stage5b_config import load_stage5b_config
from commodity_analytics.stage5c_config import load_stage5c_config
from commodity_analytics.stage5d_config import load_stage5d_config
from test_parametric_risk_schema import SCHEMAS
from test_pnl_replay import ROOT, RUN_ID, seed_base_data, make_stage5a_config
from test_stage5d_config import CONFIGS
from commodity_analytics.storage import apply_schema
import sqlite3


def _insert_generated(connection, table, rows):
    columns = list(rows[0])
    connection.executemany(
        f"INSERT OR IGNORE INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
        [tuple(row[column] for column in columns) for row in rows],
    )


def _fixture(connection):
    seed_base_data(connection, include_stage5a=False)
    market_config = load_stage2a_config(ROOT / "config" / "stage2a.toml", ROOT / "config" / "seeds.toml")
    _insert_generated(connection, "calendar", generate_calendar(market_config))
    _insert_generated(connection, "delivery_months", generate_delivery_months(market_config))
    _insert_generated(connection, "forward_curves", generate_curves(market_config))
    _insert_generated(connection, "fx_rates", generate_fx(market_config))
    extra = [
        ("U1", "BOOK-TACTICAL-TRADING", "APS", "OPEN", "PRE_DELIVERY", "SELL"),
        ("U2", "BOOK-STRUCTURED-OPTIONALITY", "HGG", "OPEN", "PRE_DELIVERY", "BUY"),
        ("U3", "BOOK-BASIS-CROSS-MARKET", "AGH", "OPEN", "PRE_DELIVERY", "BUY"),
        ("U4", "BOOK-HEDGE", "APN", "OPEN", "PRE_DELIVERY", "BUY"),
        ("I1", "BOOK-HEDGE", "APN", "SETTLED", "COMPLETED", "BUY"),
        ("I2", "BOOK-HEDGE", "APN", "EXPIRED", "COMPLETED", "BUY"),
        ("I3", "BOOK-HEDGE", "APN", "TERMINATED", "NOT_APPLICABLE", "BUY"),
    ]
    for contract_id, book, market, status, delivery, direction in extra:
        active = int(status == "OPEN")
        connection.execute(
            """INSERT INTO contracts (
                contract_id, portfolio_id, book_id, strategy, contract_type, contract_status,
                delivery_status, direction, market_id, counterparty_id, trade_date,
                delivery_start_month, delivery_end_month, nominal_period_quantity_mwh,
                quantity_unit, price_currency, price_unit, reporting_currency, maturity_bucket,
                risk_inclusion_flag, valuation_inclusion_flag, hedge_designation, hedge_relationship_id,
                termination_date
            ) SELECT ?, portfolio_id, ?, strategy, 'EUROPEAN_CALL', ?, ?, ?, ?, counterparty_id,
                trade_date, delivery_start_month, delivery_end_month, nominal_period_quantity_mwh,
                quantity_unit, price_currency, price_unit, reporting_currency, ?,
                ?, ?, hedge_designation, hedge_relationship_id, ?
              FROM contracts WHERE contract_id = 'TEST-CONTRACT-001'""",
            (contract_id, book, status, delivery, direction, market,
             "0-3_MONTHS" if active else "NOT_APPLICABLE", active, active,
             None if status != "TERMINATED" else "2025-12-30"),
        )
        if active:
            connection.execute(
                "INSERT INTO contract_delivery_periods VALUES (?, '2026-01-01', 10.0, 'PLANNED')",
                (contract_id,),
            )
        outcome = "UNSUPPORTED" if active else "EXCLUDED"
        connection.execute(
            """INSERT INTO valuation_contract_results
               (run_id, contract_id, outcome_status, policy_version, reason)
               VALUES (?, ?, ?, 'stage4-2.0', 'fixture')""",
            (RUN_ID, contract_id, outcome),
        )
    connection.execute(
        """INSERT INTO contracts (
            contract_id, portfolio_id, book_id, strategy, contract_type, contract_status,
            delivery_status, direction, market_id, counterparty_id, trade_date,
            delivery_start_month, delivery_end_month, nominal_period_quantity_mwh, quantity_unit,
            price_currency, price_unit, reporting_currency, maturity_bucket, risk_inclusion_flag,
            valuation_inclusion_flag, hedge_designation, hedge_relationship_id, termination_date
        ) SELECT 'SELL-1', portfolio_id, book_id, strategy, contract_type, contract_status,
            delivery_status, 'SELL', market_id, counterparty_id, trade_date, delivery_start_month,
            delivery_end_month, 5.0, quantity_unit, price_currency, price_unit, reporting_currency,
            maturity_bucket, risk_inclusion_flag, valuation_inclusion_flag, hedge_designation,
            hedge_relationship_id, termination_date FROM contracts WHERE contract_id = 'TEST-CONTRACT-001'"""
    )
    connection.execute("INSERT INTO fixed_forward_terms VALUES ('SELL-1', 75.0)")
    connection.execute("INSERT INTO contract_delivery_periods VALUES ('SELL-1', '2026-01-01', 5.0, 'PLANNED')")
    connection.execute(
        """INSERT INTO valuation_contract_results VALUES
           (?, 'SELL-1', 'VALUED', 'UNDISCOUNTED_FORWARD_MARK', 'stage4-2.0', NULL, -25.0, -23.75)""",
        (RUN_ID,),
    )
    connection.execute(
        """INSERT INTO valuation_delivery_results VALUES
           (?, 'SELL-1', '2025-12-31', '2026-01-01', 'APN', 5.0, 75.0, 80.0,
            -1, '2025-12-31', 0.95, -25.0, -23.75)""", (RUN_ID,),
    )
    connection.execute(
        """UPDATE valuation_run_summary SET coverage_status = 'PARTIAL', selected_contract_count = 9,
           valued_contract_count = 2, unsupported_contract_count = 4, excluded_contract_count = 3
           WHERE run_id = ?""", (RUN_ID,),
    )
    exposure = run_exposure(connection, RUN_ID, make_stage5a_config())
    assert exposure.coverage_status == "PARTIAL"
    stage5b = load_stage5b_config(*CONFIGS[2:])
    stage5c = load_stage5c_config(*CONFIGS[1:])
    replay = run_pnl_replay(connection, RUN_ID, stage5b, datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert replay.coverage_status == "PARTIAL"
    historical = run_historical_risk(connection, RUN_ID, stage5c)
    assert historical.coverage_status == "PARTIAL"
    assert historical.aggregation_group_count == 18


@pytest.fixture(scope="module")
def ready_database(tmp_path_factory):
    path = tmp_path_factory.mktemp("stage5d") / "integration.sqlite"
    apply_schema(path, SCHEMAS)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    _fixture(connection)
    connection.commit()
    yield connection
    connection.close()


def test_end_to_end_and_coverage(ready_database):
    connection = ready_database
    config = load_stage5d_config(*CONFIGS)
    summary = run_parametric_risk(connection, "PARAM-1", RUN_ID, RUN_ID, RUN_ID, RUN_ID, config)
    assert summary.run_status == "SUCCESS"
    assert summary.coverage_status == "PARTIAL"
    counts = connection.execute(
        """SELECT input_count, factor_count, covariance_count, group_count, sensitivity_count,
           result_count, diagnostic_count, diagnostic_summary_count, control_count, failed_control_count
           FROM parametric_risk_run_reconciliation WHERE parametric_run_id = 'PARAM-1'"""
    ).fetchone()
    assert counts == (26, 97, 4753, 18, 1746, 72, 14076, 18, 12, 0)
    assert connection.execute(
        """SELECT COUNT(*) FROM parametric_var_es WHERE parametric_run_id = 'PARAM-1'
           AND coverage_status = 'UNSUPPORTED_ACTIVE' AND value_at_risk_loss IS NULL"""
    ).fetchone()[0] > 0
    assert connection.execute(
        """SELECT COUNT(*) FROM parametric_interaction_scenarios WHERE parametric_run_id = 'PARAM-1'
           AND coverage_status = 'UNSUPPORTED_ACTIVE' AND interaction_chf IS NOT NULL"""
    ).fetchone()[0] == 0
    assert connection.execute(
        """SELECT MAX(ABS(residual_chf)) FROM parametric_interaction_scenarios
           WHERE parametric_run_id = 'PARAM-1' AND coverage_status = 'PARTIALLY_MEASURED'"""
    ).fetchone()[0] < 1e-8
    returns_json, fx_return = connection.execute(
        "SELECT factor_returns_json, fx_return FROM pnl_scenarios WHERE run_id = ? AND scenario_index = 1",
        (RUN_ID,),
    ).fetchone()
    commodity_return = json.loads(returns_json)["APN:1"]
    expected_interaction = 0.95 * 400.0 * commodity_return * fx_return
    exact, linear, interaction, residual = connection.execute(
        """SELECT exact_chf, linear_chf, interaction_chf, residual_chf
           FROM parametric_interaction_scenarios
           WHERE parametric_run_id = 'PARAM-1' AND aggregation_level = 'PORTFOLIO'
             AND scenario_index = 1"""
    ).fetchone()
    assert interaction == pytest.approx(expected_interaction)
    assert interaction != 0
    assert exact == pytest.approx(linear + interaction + residual)
    assert connection.execute(
        """SELECT signed_mwh, coefficient_eur, coefficient_chf FROM parametric_group_sensitivities
           WHERE parametric_run_id = 'PARAM-1' AND aggregation_level = 'PORTFOLIO'
             AND factor_id = 'APN:1'"""
    ).fetchone() == pytest.approx((5.0, 400.0, 380.0))
    assert connection.execute(
        """SELECT coefficient_eur, coefficient_chf FROM parametric_group_sensitivities
           WHERE parametric_run_id = 'PARAM-1' AND aggregation_level = 'PORTFOLIO'
             AND factor_id = 'EUR_CHF'"""
    ).fetchone() == pytest.approx((0.0, 71.25))
    scenarios = connection.execute(
        "SELECT factor_returns_json, fx_return FROM pnl_scenarios WHERE run_id = ? ORDER BY scenario_index",
        (RUN_ID,),
    ).fetchall()
    observed = np.array([(json.loads(factors)["APN:1"], fx) for factors, fx in scenarios])
    expected_covariance = np.cov(observed, rowvar=False, ddof=1)
    stored_covariance = connection.execute(
        """SELECT factor_ordinal_1, factor_ordinal_2, covariance FROM parametric_factor_covariance
           WHERE parametric_run_id = 'PARAM-1' AND
           (factor_ordinal_1, factor_ordinal_2) IN ((1,1), (1,97), (97,97))
           ORDER BY factor_ordinal_1, factor_ordinal_2"""
    ).fetchall()
    assert [row[2] for row in stored_covariance] == pytest.approx(
        [expected_covariance[0, 0], expected_covariance[0, 1], expected_covariance[1, 1]]
    )
    expected_variance = float(np.array([380.0, 71.25]) @ expected_covariance @ np.array([380.0, 71.25]))
    variance, var, es = connection.execute(
        """SELECT variance, value_at_risk_loss, expected_shortfall_loss FROM parametric_var_es
           WHERE parametric_run_id = 'PARAM-1' AND aggregation_level = 'PORTFOLIO'
             AND currency = 'CHF' AND confidence_level = 0.99"""
    ).fetchone()
    assert variance == pytest.approx(expected_variance)
    assert var == pytest.approx(2.3263478740408408 * expected_variance**0.5)
    assert es == pytest.approx(2.665214220345807 * expected_variance**0.5)
    assert connection.execute(
        """SELECT is_reconciled FROM parametric_risk_run_reconciliation
           WHERE parametric_run_id = 'PARAM-1'"""
    ).fetchone() == (1,)
    evidence = connection.execute(
        """SELECT observed_value FROM parametric_risk_control_results
           WHERE parametric_run_id = 'PARAM-1' AND control_name = 'interaction_reconciliation'"""
    ).fetchone()[0]
    assert "max_abs_residual" in evidence and "tolerance" in evidence and "scenario" in evidence
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """UPDATE parametric_var_es SET value_at_risk_loss = 0
               WHERE parametric_run_id = 'PARAM-1' AND coverage_status = 'UNSUPPORTED_ACTIVE'"""
        )
    with pytest.raises(ValueError, match="Duplicate"):
        run_parametric_risk(connection, "PARAM-2", RUN_ID, RUN_ID, RUN_ID, RUN_ID, config)


def test_changed_source_fails_closed_and_can_be_retried(ready_database):
    connection = ready_database
    config = load_stage5d_config(*CONFIGS)
    connection.execute("SAVEPOINT test_corrupt")
    try:
        original = connection.execute(
            "SELECT factor_returns_json FROM pnl_scenarios WHERE run_id = ? AND scenario_index = 1",
            (RUN_ID,),
        ).fetchone()[0]
        connection.execute(
            """UPDATE pnl_scenarios SET factor_returns_json = '{}'
               WHERE run_id = ? AND scenario_index = 1""", (RUN_ID,),
        )
        failed = run_parametric_risk(
            connection, "PARAM-BAD", RUN_ID, RUN_ID, RUN_ID, RUN_ID, config,
            rerun_version=1, rerun_reason="test corruption",
        )
        assert failed.run_status == "FAILED"
        assert failed.blocking_control_count > 0
        assert connection.execute(
            "SELECT COUNT(*) FROM parametric_var_es WHERE parametric_run_id = 'PARAM-BAD'"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM parametric_interaction_scenarios WHERE parametric_run_id = 'PARAM-BAD'"
        ).fetchone()[0] == 0
        assert connection.execute(
            """SELECT status FROM parametric_risk_control_results
               WHERE parametric_run_id = 'PARAM-BAD' AND control_name = 'input_provenance_integrity'"""
        ).fetchone() == ("FAIL",)
        assert connection.execute(
            """SELECT is_reconciled FROM parametric_risk_run_reconciliation
               WHERE parametric_run_id = 'PARAM-BAD'"""
        ).fetchone() == (1,)
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """UPDATE parametric_risk_run_summary SET run_status='SUCCESS', coverage_status='PARTIAL',
                   blocking_control_count=0, is_reconciled=1 WHERE parametric_run_id='PARAM-BAD'"""
            )
        connection.execute(
            "UPDATE pnl_scenarios SET factor_returns_json = ? WHERE run_id = ? AND scenario_index = 1",
            (original, RUN_ID),
        )
        rerun = run_parametric_risk(
            connection, "PARAM-RERUN", RUN_ID, RUN_ID, RUN_ID, RUN_ID, config,
            rerun_version=1, rerun_reason="explicit reproducibility check",
        )
        assert rerun.run_status == "SUCCESS"
        first = connection.execute(
            """SELECT currency, confidence_level, value_at_risk_loss, expected_shortfall_loss
               FROM parametric_var_es WHERE parametric_run_id = 'PARAM-1'
               AND aggregation_level = 'PORTFOLIO' ORDER BY currency, confidence_level"""
        ).fetchall()
        second = connection.execute(
            """SELECT currency, confidence_level, value_at_risk_loss, expected_shortfall_loss
               FROM parametric_var_es WHERE parametric_run_id = 'PARAM-RERUN'
               AND aggregation_level = 'PORTFOLIO' ORDER BY currency, confidence_level"""
        ).fetchall()
        assert first == second
    finally:
        connection.execute("ROLLBACK TO SAVEPOINT test_corrupt")
        connection.execute("RELEASE SAVEPOINT test_corrupt")


def test_missing_scenario_factors_are_rejected_even_without_prior_run_comparison(ready_database):
    connection = ready_database
    config = load_stage5d_config(*CONFIGS)
    connection.execute("SAVEPOINT test_invalid_factor")
    try:
        connection.execute(
            "UPDATE pnl_scenarios SET factor_returns_json = '{}' WHERE run_id = ? AND scenario_index = 1",
            (RUN_ID,),
        )
        inputs = collect_pnl_preflight(connection, RUN_ID, config.stage5b)
        with pytest.raises(ControlFailure, match="factor keys"):
            _factor_panel(connection, RUN_ID, inputs, config)
    finally:
        connection.execute("ROLLBACK TO SAVEPOINT test_invalid_factor")
        connection.execute("RELEASE SAVEPOINT test_invalid_factor")


def test_material_chf_residual_is_blocked(ready_database):
    connection = ready_database
    config = load_stage5d_config(*CONFIGS)
    ids = (RUN_ID,) * 4
    inputs, historical, coverage = _check_sources(connection, ids, config)
    factors, panel, _ = _factor_panel(connection, RUN_ID, inputs, config)
    eur, chf, _, fx, members = _sensitivities(connection, inputs, coverage, factors, config)
    chf[:, -1] += 1000.0
    with pytest.raises(ControlFailure, match="residual .* tolerance"):
        _replay_checks(connection, RUN_ID, inputs, historical, coverage, members, eur, chf, panel, fx, config)


def test_missing_lineage_persists_failed_control_evidence(ready_database):
    connection = ready_database
    config = load_stage5d_config(*CONFIGS)
    result = run_parametric_risk(
        connection, "PARAM-MISSING", "missing", "missing", "missing", "missing", config,
    )
    assert result.run_status == "FAILED"
    assert connection.execute(
        """SELECT valuation_run_id, exposure_run_id, replay_run_id, historical_risk_run_id
           FROM parametric_risk_run_summary WHERE parametric_run_id = 'PARAM-MISSING'"""
    ).fetchone() == (None, None, None, None)
    assert connection.execute(
        """SELECT status FROM parametric_risk_control_results
           WHERE parametric_run_id = 'PARAM-MISSING' AND control_name = 'source_run_eligibility'"""
    ).fetchone() == ("FAIL",)
    assert connection.execute(
        """SELECT is_reconciled FROM parametric_risk_run_reconciliation
           WHERE parametric_run_id = 'PARAM-MISSING'"""
    ).fetchone() == (1,)


def test_engine_rejects_altered_method_before_creating_run(ready_database):
    config = load_stage5d_config(*CONFIGS)
    altered = replace(config, stage5b=replace(config.stage5b, fx_method="UNPAIRED"))
    with pytest.raises(ValueError, match="Invalid Stage 5D configuration"):
        run_parametric_risk(ready_database, "PARAM-INVALID", RUN_ID, RUN_ID, RUN_ID, RUN_ID, altered)
    assert ready_database.execute(
        "SELECT COUNT(*) FROM parametric_risk_run_summary WHERE parametric_run_id = 'PARAM-INVALID'"
    ).fetchone() == (0,)
