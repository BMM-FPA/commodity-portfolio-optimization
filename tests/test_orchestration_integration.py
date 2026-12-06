import hashlib
import importlib
import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from commodity_analytics import orchestration


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config"
MIGRATIONS = ROOT / "sql" / "sqlite"


def run(path, run_id):
    orchestration.create_database(
        path, run_id, "2026-01-01T00:00:00Z",
        stage2a_path=CONFIG / "stage2a.toml", stage3_path=CONFIG / "stage3.toml",
        seeds_path=CONFIG / "seeds.toml",
    )


def test_fresh_database_success_graph_evidence_and_reproducibility(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("Analytical API must not be invoked in Step 3")

    for module, name in (
        ("valuation_controls", "validate_valuation_preflight"), ("valuation_engine", "run_valuation"),
        ("exposure_engine", "run_exposure"), ("pnl_replay", "run_pnl_replay"),
        ("historical_risk", "run_historical_risk"), ("parametric_risk", "run_parametric_risk"),
        ("volatility_forecast", "run_volatility_forecast"), ("monte_carlo_risk", "run_monte_carlo_risk"),
        ("stress_scenario_analysis", "run_stress_scenario_analysis"),
        ("historical_replay_pnl_attribution", "run_historical_replay_pnl_attribution"),
        ("limit_monitoring", "run_limit_monitoring"), ("hedge_optimisation", "run_hedge_optimisation"),
    ):
        monkeypatch.setattr(importlib.import_module(f"commodity_analytics.{module}"), name, unexpected)
    first, second = tmp_path / "first.sqlite", tmp_path / "second.sqlite"
    run(first, "RUN-A")
    run(second, "RUN-B")
    snapshots = []
    for path, run_id in ((first, "RUN-A"), (second, "RUN-B")):
        connection = sqlite3.connect(path)
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            status, environment = connection.execute(
                "SELECT status, environment_evidence FROM orchestration_runs WHERE orchestration_run_id=?", (run_id,)
            ).fetchone()
            assert status == "RUNNING"
            assert {"python", "sqlite", "operating_system", "architecture", "numpy", "highspy", "highs", "implementation"} <= set(json.loads(environment))
            steps = connection.execute("SELECT step_name, status FROM orchestration_steps ORDER BY step_order").fetchall()
            assert [name for name, _ in steps] == list(orchestration.STEPS)
            assert [status for _, status in steps] == ["SUCCESS"] * 3 + ["PENDING"] * 14
            dependencies = set(connection.execute("SELECT step_name, depends_on_step_name FROM orchestration_step_dependencies"))
            assert dependencies == {(step, dependency) for step, values in orchestration.DEPENDENCIES.items() for dependency in values}
            assert ("STAGE_5I_LIMIT_MONITORING", "STAGE_5J_HEDGE_OPTIMISATION") not in dependencies
            assert ("STAGE_5J_HEDGE_OPTIMISATION", "STAGE_5I_LIMIT_MONITORING") not in dependencies
            migrations = connection.execute(
                "SELECT input_name, content_fingerprint, snapshot FROM orchestration_inputs WHERE input_kind='MIGRATION' ORDER BY input_name"
            ).fetchall()
            assert [name for name, _, _ in migrations] == [f"migration:{name}" for name in orchestration.MIGRATION_NAMES]
            for name, digest, snapshot in migrations:
                contents = (MIGRATIONS / name.removeprefix("migration:")).read_bytes()
                assert digest == hashlib.sha256(contents).hexdigest()
                assert snapshot.encode("utf-8") == contents
            assert connection.execute("SELECT COUNT(*) FROM contracts").fetchone() == (1000,)
            assert connection.execute("SELECT COUNT(*) FROM forward_curves").fetchone() == (75168,)
            assert connection.execute("SELECT COUNT(*) FROM markets WHERE is_synthetic=1").fetchone() == (4,)
            assert connection.execute("SELECT COUNT(*) FROM stage3_reconciliation WHERE is_reconciled<>1").fetchone() == (0,)
            assert connection.execute("SELECT COUNT(*) FROM orchestration_controls WHERE status<>'PASS'").fetchone() == (0,)
            assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
            assert connection.execute("SELECT COUNT(*) FROM valuation_runs").fetchone() == (0,)
            snapshots.append(connection.execute(
                "SELECT input_name, record_count, content_fingerprint FROM orchestration_inputs ORDER BY input_name"
            ).fetchall())
        finally:
            connection.close()
    assert snapshots[0] == snapshots[1]


@pytest.fixture(scope="module")
def generated_inputs(tmp_path_factory):
    path = tmp_path_factory.mktemp("step4-inputs") / "generated.sqlite"
    run(path, "RUN")
    return path


def _paths():
    return {
        "stage2a": CONFIG / "stage2a.toml", "stage3": CONFIG / "stage3.toml",
        "seeds": CONFIG / "seeds.toml",
        **{name: CONFIG / f"{name}.toml" for name in
           ("stage4", "stage4_2", "stage5", "stage5b", "stage5c", "stage5d")},
    }


def _connection_from_generated(tmp_path, generated_inputs):
    path = tmp_path / "run.sqlite"
    shutil.copyfile(generated_inputs, path)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def test_generated_fresh_database_through_5d(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("Stage 5E or later must not execute")

    for module, name in (
        ("volatility_forecast", "run_volatility_forecast"),
        ("monte_carlo_risk", "run_monte_carlo_risk"),
        ("stress_scenario_analysis", "run_stress_scenario_analysis"),
        ("historical_replay_pnl_attribution", "run_historical_replay_pnl_attribution"),
        ("limit_monitoring", "run_limit_monitoring"),
        ("hedge_optimisation", "run_hedge_optimisation"),
    ):
        monkeypatch.setattr(importlib.import_module(f"commodity_analytics.{module}"), name, unexpected)
    def require_no_transaction(original):
        def checked(connection, *args, **kwargs):
            assert not connection.in_transaction
            return original(connection, *args, **kwargs)
        return checked
    for module, name in (
        (orchestration.valuation_engine, "run_valuation"),
        (orchestration.exposure_engine, "run_exposure"),
        (orchestration.pnl_replay, "run_pnl_replay"),
        (orchestration.historical_risk, "run_historical_risk"),
        (orchestration.parametric_risk, "run_parametric_risk"),
    ):
        monkeypatch.setattr(module, name, require_no_transaction(getattr(module, name)))
    path = tmp_path / "through-5d.sqlite"
    orchestration.create_database(
        path, "RUN", "2026-01-01T00:00:00Z", stage2a_path=CONFIG / "stage2a.toml",
        stage3_path=CONFIG / "stage3.toml", seeds_path=CONFIG / "seeds.toml", through_stage5d=True,
    )
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("SELECT status FROM orchestration_runs").fetchone() == ("RUNNING",)
        steps = connection.execute(
            "SELECT step_name, status, native_run_id FROM orchestration_steps ORDER BY step_order"
        ).fetchall()
        assert [row[1] for row in steps] == ["SUCCESS"] * 10 + ["PENDING"] * 7
        assert [row[2] for row in steps[3:10]] == ["RUN:4.1"] + ["RUN:base"] * 5 + ["RUN:5D"]
        assert set(connection.execute("SELECT step_name, depends_on_step_name FROM orchestration_step_dependencies")) == {
            (step, dep) for step, dependencies in orchestration.DEPENDENCIES.items() for dep in dependencies
        }
        assert connection.execute(
            "SELECT stage, run_status FROM run_manifest ORDER BY stage"
        ).fetchall() == [("4.1", "SUCCESS"), ("4.2", "SUCCESS")]
        assert connection.execute(
            "SELECT COUNT(*) FROM validation_results WHERE run_id='RUN:4.1' AND status='PASS'"
        ).fetchone()[0] > 4
        assert connection.execute(
            "SELECT COUNT(*) FROM orchestration_inputs WHERE input_kind='VALUATION_PREFLIGHT'"
        ).fetchone() == (4,)
        assert connection.execute(
            """SELECT record_count, length(content_fingerprint) FROM orchestration_inputs
               WHERE input_name='native:STAGE_5D_PARAMETRIC_RISK:parametric_risk_factors'"""
        ).fetchone() == (97, 64)
        assert connection.execute(
            "SELECT COUNT(*) FROM valuation_run_inputs WHERE run_id='RUN:base'"
        ).fetchone() == (4,)
        for view in (
            "valuation_run_reconciliation", "exposure_run_reconciliation", "pnl_run_reconciliation",
            "historical_risk_run_reconciliation", "historical_risk_group_coverage_reconciliation",
        ):
            assert connection.execute(f"SELECT is_reconciled FROM {view} WHERE run_id='RUN:base'").fetchone() == (1,)
        assert connection.execute(
            """SELECT run_status, coverage_status, valuation_run_id, exposure_run_id, replay_run_id,
                      historical_risk_run_id, is_reconciled FROM parametric_risk_run_summary"""
        ).fetchone() == ("SUCCESS", "PARTIAL", "RUN:base", "RUN:base", "RUN:base", "RUN:base", 1)
        assert connection.execute(
            "SELECT is_reconciled FROM parametric_risk_run_reconciliation WHERE parametric_run_id='RUN:5D'"
        ).fetchone() == (1,)
        assert connection.execute(
            "SELECT valued_contract_count, excluded_contract_count, unsupported_contract_count FROM valuation_run_summary"
        ).fetchone() == (106, 200, 694)
        assert connection.execute(
            "SELECT COUNT(*) FROM historical_risk_group_coverage WHERE coverage_status='PARTIALLY_MEASURED'"
        ).fetchone()[0] > 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


@pytest.mark.parametrize("failure_step", orchestration.ANALYTICAL_STEPS)
def test_native_failures_retain_evidence_and_block_dependents(tmp_path, generated_inputs, monkeypatch, failure_step):
    connection = _connection_from_generated(tmp_path, generated_inputs)
    if failure_step == "STAGE_4_1_PREFLIGHT":
        original = orchestration.valuation_controls.validate_valuation_preflight
        def fail_preflight(*args, **kwargs):
            controls = original(*args, **kwargs)
            controls[0] = {**controls[0], "status": "FAIL", "exception_message": "test preflight failure"}
            return controls
        monkeypatch.setattr(orchestration.valuation_controls, "validate_valuation_preflight", fail_preflight)
    elif failure_step == "STAGE_4_2_VALUATION":
        original = orchestration.valuation_engine.run_valuation
        def fail_valuation(con, run_id, config):
            con.execute(
                """DELETE FROM forward_curves WHERE (valuation_date, market_id, delivery_month) IN (
                   SELECT ?, c.market_id, d.delivery_month FROM contracts c
                   JOIN contract_delivery_periods d USING (contract_id)
                   WHERE c.contract_type='FIXED_PRICE_FORWARD' AND c.contract_status='OPEN'
                     AND c.delivery_status='PRE_DELIVERY' LIMIT 1)""",
                (config.valuation_date.isoformat(),),
            )
            return original(con, run_id, config)
        monkeypatch.setattr(orchestration.valuation_engine, "run_valuation", fail_valuation)
    elif failure_step == "STAGE_5A_EXPOSURE":
        original = orchestration.exposure_engine.run_exposure
        def fail_exposure(con, run_id, config):
            con.execute(
                """UPDATE valuation_delivery_results SET quantity_mwh=quantity_mwh+1
                   WHERE rowid=(SELECT MIN(rowid) FROM valuation_delivery_results)"""
            )
            return original(con, run_id, config)
        monkeypatch.setattr(orchestration.exposure_engine, "run_exposure", fail_exposure)
    elif failure_step == "STAGE_5B_PNL_REPLAY":
        original = orchestration.pnl_replay.run_pnl_replay
        def fail_replay(con, run_id, config):
            con.execute("DELETE FROM fx_rates WHERE fx_date=(SELECT MIN(fx_date) FROM fx_rates)")
            return original(con, run_id, config)
        monkeypatch.setattr(orchestration.pnl_replay, "run_pnl_replay", fail_replay)
    elif failure_step == "STAGE_5C_HISTORICAL_RISK":
        original = orchestration.historical_risk.run_historical_risk
        def fail_historical(con, run_id, config):
            con.execute(
                """UPDATE pnl_aggregations SET pnl_eur=pnl_eur+100
                   WHERE scenario_index=1 AND aggregation_level='PORTFOLIO'"""
            )
            return original(con, run_id, config)
        monkeypatch.setattr(orchestration.historical_risk, "run_historical_risk", fail_historical)
    elif failure_step == "STAGE_5C_1_COVERAGE":
        original = orchestration._verify_native
        def fail_coverage(con, step, native_id):
            if step == failure_step:
                con.execute(
                    "DELETE FROM historical_risk_group_coverage WHERE rowid=(SELECT MIN(rowid) FROM historical_risk_group_coverage)"
                )
            return original(con, step, native_id)
        monkeypatch.setattr(orchestration, "_verify_native", fail_coverage)
    else:
        original = orchestration.parametric_risk.run_parametric_risk
        def fail_parametric(con, *args, **kwargs):
            con.execute("UPDATE pnl_scenarios SET factor_returns_json='{}' WHERE scenario_index=1")
            return original(con, *args, **kwargs)
        monkeypatch.setattr(orchestration.parametric_risk, "run_parametric_risk", fail_parametric)
    try:
        with pytest.raises((ValueError, orchestration.OrchestrationError)):
            orchestration._run_through_5d(connection, "RUN", _paths())
        assert connection.execute(
            "SELECT status, failure_phase FROM orchestration_runs"
        ).fetchone() == ("FAILED", failure_step)
        statuses = dict(connection.execute("SELECT step_name, status FROM orchestration_steps"))
        assert statuses[failure_step] == "FAILED"
        blocked = {failure_step}
        for step in orchestration.STEPS:
            if any(dependency in blocked for dependency in orchestration.DEPENDENCIES.get(step, ())):
                blocked.add(step)
                assert statuses[step] == "BLOCKED"
        assert connection.execute(
            "SELECT status FROM orchestration_controls WHERE step_name=? AND control_name='stage_execution'",
            (failure_step,),
        ).fetchone() == ("FAIL",)
        if failure_step == "STAGE_4_1_PREFLIGHT":
            assert connection.execute("SELECT COUNT(*) FROM validation_results WHERE status='FAIL'").fetchone()[0] > 0
        elif failure_step == "STAGE_4_2_VALUATION":
            assert connection.execute("SELECT coverage_status FROM valuation_run_summary").fetchone() == ("FAILED",)
        elif failure_step == "STAGE_5A_EXPOSURE":
            assert connection.execute("SELECT COUNT(*) FROM exposure_control_results WHERE status='FAIL'").fetchone()[0] > 0
        elif failure_step == "STAGE_5B_PNL_REPLAY":
            assert connection.execute("SELECT coverage_status FROM pnl_run_summary").fetchone() == ("FAILED",)
        elif failure_step == "STAGE_5C_HISTORICAL_RISK":
            assert connection.execute("SELECT coverage_status FROM historical_risk_run_summary").fetchone() == ("FAILED",)
        elif failure_step == "STAGE_5C_1_COVERAGE":
            assert connection.execute(
                "SELECT is_reconciled FROM historical_risk_group_coverage_reconciliation"
            ).fetchone() == (0,)
            assert connection.execute("SELECT coverage_status FROM historical_risk_run_summary").fetchone() == ("PARTIAL",)
        elif failure_step == "STAGE_5D_PARAMETRIC_RISK":
            assert connection.execute("SELECT run_status FROM parametric_risk_run_summary").fetchone() == ("FAILED",)
        if failure_step != "STAGE_5D_PARAMETRIC_RISK":
            assert connection.execute("SELECT COUNT(*) FROM parametric_risk_run_summary").fetchone() == (0,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_source_mutation_is_detected_after_valuation(tmp_path, generated_inputs, monkeypatch):
    connection = _connection_from_generated(tmp_path, generated_inputs)
    original = orchestration.valuation_engine.run_valuation
    def mutate(con, *args):
        result = original(con, *args)
        con.execute("UPDATE spot_prices SET spot_price_eur_mwh=spot_price_eur_mwh+1 WHERE rowid=1")
        return result
    monkeypatch.setattr(orchestration.valuation_engine, "run_valuation", mutate)
    try:
        with pytest.raises(orchestration.OrchestrationError, match="fingerprint changed"):
            orchestration._run_through_5d(connection, "RUN", _paths())
        assert connection.execute("SELECT failure_phase FROM orchestration_runs").fetchone() == ("STAGE_4_2_VALUATION",)
        assert connection.execute("SELECT COUNT(*) FROM exposure_run_summary").fetchone() == (0,)
    finally:
        connection.close()


def test_changed_input_before_preflight_is_rejected(tmp_path, generated_inputs):
    connection = _connection_from_generated(tmp_path, generated_inputs)
    try:
        connection.execute("UPDATE markets SET market_name=market_name || ' changed' WHERE rowid=1")
        connection.commit()
        with pytest.raises(orchestration.OrchestrationError, match="Generated source fingerprint changed: markets"):
            orchestration._run_through_5d(connection, "RUN", _paths())
        assert connection.execute("SELECT failure_phase FROM orchestration_runs").fetchone() == ("STAGE_4_1_PREFLIGHT",)
        assert connection.execute("SELECT COUNT(*) FROM valuation_runs").fetchone() == (0,)
    finally:
        connection.close()


def test_missing_exposure_aggregation_is_not_accepted(tmp_path, generated_inputs, monkeypatch):
    connection = _connection_from_generated(tmp_path, generated_inputs)
    original = orchestration.exposure_engine.run_exposure
    def corrupt(con, *args):
        result = original(con, *args)
        con.execute("DELETE FROM exposure_aggregations WHERE rowid=(SELECT MIN(rowid) FROM exposure_aggregations WHERE aggregation_level='BOOK')")
        return result
    monkeypatch.setattr(orchestration.exposure_engine, "run_exposure", corrupt)
    try:
        with pytest.raises(orchestration.OrchestrationError, match="aggregation or control counts"):
            orchestration._run_through_5d(connection, "RUN", _paths())
        assert connection.execute("SELECT failure_phase FROM orchestration_runs").fetchone() == ("STAGE_5A_EXPOSURE",)
        assert connection.execute("SELECT COUNT(*) FROM pnl_run_summary").fetchone() == (0,)
    finally:
        connection.close()
