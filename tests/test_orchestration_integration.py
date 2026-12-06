import hashlib
import importlib
import json
import sqlite3
from pathlib import Path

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
