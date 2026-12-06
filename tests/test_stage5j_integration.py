import sqlite3

import pytest

from commodity_analytics.hedge_optimisation import Stage5JSchemaError, _Failure, _Solver, run_hedge_optimisation
from commodity_analytics.parametric_risk import run_parametric_risk
from commodity_analytics.stage5d_config import load_stage5d_config
from commodity_analytics.stage5j_config import load_stage5j_config
from commodity_analytics.storage import apply_schema
from test_parametric_risk_schema import SCHEMAS
from test_stage5d_config import CONFIGS
from test_stage5d_integration import RUN_ID, ready_database
from test_stage5j_config import ROOT, mandate, universe, write


@pytest.fixture(scope="module")
def hedge_database(ready_database):
    connection = ready_database
    connection.executescript((ROOT / "sql" / "sqlite" / "016_hedge_optimisation.sql").read_text(encoding="utf-8"))
    result = run_parametric_risk(connection, "PARAM-5J", RUN_ID, RUN_ID, RUN_ID, RUN_ID, load_stage5d_config(*CONFIGS))
    assert result.run_status == "SUCCESS"
    return connection


def test_partial_portfolio_direct_hedge(hedge_database, tmp_path):
    result = run_hedge_optimisation(
        hedge_database, "HEDGE-1", parametric_run_id="PARAM-5J",
        config=load_stage5j_config(ROOT / "config" / "stage5j.toml"),
        synthetic_universe_path=write(tmp_path / "universe.json", universe()),
        optimisation_mandate_path=write(tmp_path / "mandate.json", mandate()),
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    assert result.run_status == "SUCCESS", result.issue
    assert result.coverage_status == "PARTIALLY_MEASURED"
    assert hedge_database.execute("""
        SELECT total_known_physical_mwh, supported_valued_mwh, unsupported_physical_mwh
        FROM hedge_optimisation_positions WHERE hedge_optimisation_run_id='HEDGE-1'
          AND market_id='APN' AND delivery_month='2026-01-01'
    """).fetchone() == pytest.approx((15, 5, 10))
    assert hedge_database.execute("""
        SELECT COUNT(*) FROM hedge_optimisation_inputs
        WHERE hedge_optimisation_run_id='HEDGE-1' AND presence_status='PRESENT'
    """).fetchone() == (42,)
    assert hedge_database.execute("""
        SELECT COUNT(*) FROM hedge_optimisation_constraints WHERE hedge_optimisation_run_id='HEDGE-1'
    """).fetchone() == (8,)
    assert hedge_database.execute("""
        SELECT COUNT(*) FROM hedge_optimisation_solver_steps WHERE hedge_optimisation_run_id='HEDGE-1'
          AND solver_status='OPTIMAL'
    """).fetchone() == (4,)
    assert hedge_database.execute("""
        SELECT COUNT(*) FROM hedge_optimisation_risk WHERE hedge_optimisation_run_id='HEDGE-1'
          AND coverage_label='MEASURED_SUBSET_ONLY'
    """).fetchone() == (4,)
    rows = hedge_database.execute("""
        SELECT post_chf FROM hedge_optimisation_scenarios
        WHERE hedge_optimisation_run_id='HEDGE-1' ORDER BY post_chf
    """).fetchall()
    expected_es = -(sum(row[0] for row in rows[:7]) + 0.82 * rows[7][0]) / 7.82
    observed_es = hedge_database.execute("""
        SELECT post_es FROM hedge_optimisation_risk WHERE hedge_optimisation_run_id='HEDGE-1'
          AND currency='CHF' AND confidence_bps=9900
    """).fetchone()[0]
    assert observed_es == pytest.approx(expected_es)
    assert hedge_database.execute("SELECT COUNT(*) FROM hedge_relationships").fetchone() == (0,)
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        hedge_database.execute("UPDATE hedge_optimisation_positions SET total_known_physical_mwh=0 WHERE hedge_optimisation_run_id='HEDGE-1'")
    hedge_database.rollback()
    rerun = run_hedge_optimisation(
        hedge_database, "HEDGE-1-RERUN", parametric_run_id="PARAM-5J",
        config=load_stage5j_config(ROOT / "config" / "stage5j.toml"),
        synthetic_universe_path=tmp_path / "universe.json", optimisation_mandate_path=tmp_path / "mandate.json",
        monitoring_cutoff_utc="2026-01-01T00:00:00Z", rerun_version=1, rerun_reason="synthetic test",
    )
    assert rerun.run_status == "SUCCESS", rerun.issue
    results = hedge_database.execute("""
        SELECT signed_mwh FROM hedge_optimisation_recommendations
        WHERE hedge_optimisation_run_id IN ('HEDGE-1', 'HEDGE-1-RERUN')
        ORDER BY hedge_optimisation_run_id
    """).fetchall()
    assert results[0] == pytest.approx(results[1])
    hedge_database.execute("""
        UPDATE parametric_group_sensitivities SET coefficient_eur=coefficient_eur+1
        WHERE parametric_run_id='PARAM-5J' AND aggregation_level='PORTFOLIO' AND factor_id='APN:1'
    """)
    hedge_database.commit()
    try:
        altered = run_hedge_optimisation(
            hedge_database, "HEDGE-TAMPER", parametric_run_id="PARAM-5J",
            config=load_stage5j_config(ROOT / "config" / "stage5j.toml"),
            synthetic_universe_path=tmp_path / "universe.json",
            optimisation_mandate_path=tmp_path / "mandate.json",
            monitoring_cutoff_utc="2026-01-03T00:00:00Z",
        )
        assert altered.run_status == "FAILED"
        assert "previous successful" in altered.issue
    finally:
        hedge_database.execute("""
            UPDATE parametric_group_sensitivities SET coefficient_eur=coefficient_eur-1
            WHERE parametric_run_id='PARAM-5J' AND aggregation_level='PORTFOLIO' AND factor_id='APN:1'
        """)
        hedge_database.commit()


def test_missing_artifact_persists_failure(hedge_database, tmp_path):
    result = run_hedge_optimisation(
        hedge_database, "HEDGE-MISSING", parametric_run_id="PARAM-5J",
        config=load_stage5j_config(ROOT / "config" / "stage5j.toml"),
        synthetic_universe_path=tmp_path / "missing.json", optimisation_mandate_path=None,
        monitoring_cutoff_utc="2026-01-02T00:00:00Z",
    )
    assert result.run_status == "FAILED"
    assert hedge_database.execute("""
        SELECT input_count, control_count, recommendation_count
        FROM hedge_optimisation_run_reconciliation WHERE hedge_optimisation_run_id='HEDGE-MISSING'
    """).fetchone() == (42, 16, 0)


def test_partial_portfolio_requires_explicit_permission(hedge_database, tmp_path):
    policy = mandate()
    policy["allow_measured_subset"] = False
    result = run_hedge_optimisation(
        hedge_database, "HEDGE-DISALLOWED", parametric_run_id="PARAM-5J",
        config=load_stage5j_config(ROOT / "config" / "stage5j.toml"),
        synthetic_universe_path=write(tmp_path / "universe.json", universe()),
        optimisation_mandate_path=write(tmp_path / "mandate.json", policy),
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    assert result.run_status == "FAILED"
    assert "measured-subset" in result.issue
    assert hedge_database.execute("""
        SELECT COUNT(*) FROM hedge_optimisation_recommendations WHERE hedge_optimisation_run_id='HEDGE-DISALLOWED'
    """).fetchone() == (0,)


def test_zero_measured_exposure_is_not_a_hedge(hedge_database, tmp_path):
    catalogue = universe()
    catalogue["instruments"][0]["market_id"] = "APS"
    result = run_hedge_optimisation(
        hedge_database, "HEDGE-ZERO", parametric_run_id="PARAM-5J",
        config=load_stage5j_config(ROOT / "config" / "stage5j.toml"),
        synthetic_universe_path=write(tmp_path / "universe.json", catalogue),
        optimisation_mandate_path=write(tmp_path / "mandate.json", mandate()),
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    assert result.run_status == "FAILED"
    assert "No eligible direct" in result.issue


def test_solver_failure_persists_evidence_without_outputs(hedge_database, tmp_path, monkeypatch):
    def fail_solver(self):
        raise _Failure("solver_status", "Synthetic solver failure")

    monkeypatch.setattr(_Solver, "solve", fail_solver)
    result = run_hedge_optimisation(
        hedge_database, "HEDGE-SOLVER-FAIL", parametric_run_id="PARAM-5J",
        config=load_stage5j_config(ROOT / "config" / "stage5j.toml"),
        synthetic_universe_path=write(tmp_path / "universe.json", universe()),
        optimisation_mandate_path=write(tmp_path / "mandate.json", mandate()),
        monitoring_cutoff_utc="2026-01-02T00:00:00Z",
    )
    assert result.run_status == "FAILED"
    assert hedge_database.execute("""
        SELECT solver_status, evidence FROM hedge_optimisation_solver_run
        WHERE hedge_optimisation_run_id='HEDGE-SOLVER-FAIL'
    """).fetchone() == ("FAILED", "Synthetic solver failure")
    assert hedge_database.execute("""
        SELECT COUNT(*) FROM hedge_optimisation_scenarios
        WHERE hedge_optimisation_run_id='HEDGE-SOLVER-FAIL'
    """).fetchone() == (0,)


def test_feasible_outside_position_persists_reconciled_bound(hedge_database, tmp_path):
    catalogue = universe()
    catalogue["instruments"][0]["post_position_max_mwh"] = "10"
    result = run_hedge_optimisation(
        hedge_database, "HEDGE-CORRECTED", parametric_run_id="PARAM-5J",
        config=load_stage5j_config(ROOT / "config" / "stage5j.toml"),
        synthetic_universe_path=write(tmp_path / "universe.json", catalogue),
        optimisation_mandate_path=write(tmp_path / "mandate.json", mandate()),
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    assert result.run_status == "SUCCESS", result.issue
    position = hedge_database.execute("""
        SELECT total_known_physical_mwh, supported_valued_mwh, unsupported_physical_mwh,
               proposed_hedge_mwh, post_total_physical_mwh, post_measured_risk_mwh
        FROM hedge_optimisation_positions WHERE hedge_optimisation_run_id='HEDGE-CORRECTED'
          AND market_id='APN' AND delivery_month='2026-01-01'
    """).fetchone()
    assert position == pytest.approx((15, 5, 10, -5, 10, 0), abs=1e-6)
    bound = hedge_database.execute("""
        SELECT bound_value, observed_value, slack FROM hedge_optimisation_constraints
        WHERE hedge_optimisation_run_id='HEDGE-CORRECTED' AND constraint_id='POSITION_MAX:TEST-APN'
    """).fetchone()
    assert bound == pytest.approx((10, 10, 0), abs=1e-6)
    assert hedge_database.execute("""
        SELECT counts_reconcile FROM hedge_optimisation_run_reconciliation
        WHERE hedge_optimisation_run_id='HEDGE-CORRECTED'
    """).fetchone() == (1,)


def test_existing_position_outside_governed_bounds_fails(hedge_database, tmp_path):
    catalogue = universe()
    catalogue["instruments"][0]["post_position_max_mwh"] = "1"
    result = run_hedge_optimisation(
        hedge_database, "HEDGE-OUTSIDE", parametric_run_id="PARAM-5J",
        config=load_stage5j_config(ROOT / "config" / "stage5j.toml"),
        synthetic_universe_path=write(tmp_path / "universe.json", catalogue),
        optimisation_mandate_path=write(tmp_path / "mandate.json", mandate()),
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    assert result.run_status == "FAILED"
    assert "kInfeasible" in result.issue
    assert hedge_database.execute("""
        SELECT solver_status, evidence FROM hedge_optimisation_solver_run
        WHERE hedge_optimisation_run_id='HEDGE-OUTSIDE'
    """).fetchone() == ("FAILED", result.issue)
    assert hedge_database.execute("""
        SELECT step_name, solver_status FROM hedge_optimisation_solver_steps
        WHERE hedge_optimisation_run_id='HEDGE-OUTSIDE'
    """).fetchall() == [("ES", "HighsModelStatus.kInfeasible")]
    assert hedge_database.execute("""
        SELECT status FROM hedge_optimisation_controls
        WHERE hedge_optimisation_run_id='HEDGE-OUTSIDE' AND control_name='solver_status'
    """).fetchone() == ("FAIL",)
    assert hedge_database.execute("""
        SELECT input_count, control_count, recommendation_count, counts_reconcile
        FROM hedge_optimisation_run_reconciliation WHERE hedge_optimisation_run_id='HEDGE-OUTSIDE'
    """).fetchone() == (42, 16, 0, 1)


@pytest.fixture
def empty_hedge_database(tmp_path):
    path = tmp_path / "schema-test.sqlite"
    apply_schema(path, [*SCHEMAS, ROOT / "sql" / "sqlite" / "016_hedge_optimisation.sql"])
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys=ON")
    yield connection
    connection.close()


def _schema_test_run(connection, tmp_path):
    return run_hedge_optimisation(
        connection, "SCHEMA-TEST", parametric_run_id="ABSENT-PARAMETRIC",
        config=load_stage5j_config(ROOT / "config" / "stage5j.toml"),
        synthetic_universe_path=write(tmp_path / "universe.json", universe()),
        optimisation_mandate_path=write(tmp_path / "mandate.json", mandate()),
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )


def _assert_schema_test_evidence(connection, expected):
    for table, count in expected.items():
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone():
            assert connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (count,)
    for table in (
        "hedge_optimisation_instruments", "hedge_optimisation_coverage",
        "hedge_optimisation_positions", "hedge_optimisation_recommendations",
        "hedge_optimisation_scenarios", "hedge_optimisation_factor_exposure",
        "hedge_optimisation_risk", "hedge_optimisation_constraints",
        "hedge_optimisation_solver_steps",
    ):
        assert connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)
    assert not connection.in_transaction
    assert connection.execute("PRAGMA foreign_keys").fetchone() == (1,)


_EVIDENCE_COUNTS = {
    "hedge_optimisation_run_summary": 1,
    "hedge_optimisation_inputs": 42,
    "hedge_optimisation_controls": 16,
    "hedge_optimisation_solver_run": 1,
    "hedge_optimisation_issues": 1,
}


@pytest.mark.parametrize(("ddl", "object_name"), [
    ("DROP TABLE hedge_optimisation_issues", "hedge_optimisation_issues"),
    ("ALTER TABLE hedge_optimisation_issues RENAME COLUMN evidence TO invalid_evidence", "hedge_optimisation_issues"),
    ("ALTER TABLE hedge_optimisation_issues ADD COLUMN extra TEXT NOT NULL", "hedge_optimisation_issues"),
    ("""DROP TABLE hedge_optimisation_issues;
        CREATE TABLE hedge_optimisation_issues (
            hedge_optimisation_run_id TEXT NOT NULL, issue_id TEXT NOT NULL,
            issue_code TEXT NOT NULL, evidence TEXT NOT NULL,
            PRIMARY KEY (hedge_optimisation_run_id, issue_id))""", "hedge_optimisation_issues"),
    ("DROP TABLE parametric_risk_run_summary", "parametric_risk_run_summary"),
    ("""DROP TABLE parametric_risk_run_summary;
        CREATE TABLE parametric_risk_run_summary (unrelated TEXT)""", "parametric_risk_run_summary"),
])
def test_unavailable_evidence_infrastructure_fails_before_run(empty_hedge_database, tmp_path, ddl, object_name):
    connection = empty_hedge_database
    connection.executescript(ddl)
    with pytest.raises(Stage5JSchemaError, match=object_name):
        _schema_test_run(connection, tmp_path)
    _assert_schema_test_evidence(connection, {name: 0 for name in _EVIDENCE_COUNTS})


@pytest.mark.parametrize(("ddl", "diagnostic"), [
    ("DROP TABLE hedge_relationships", "no such table: hedge_relationships"),
    ("DROP VIEW exposure_run_reconciliation", "no such table: exposure_run_reconciliation"),
    ("ALTER TABLE exposure_run_summary RENAME COLUMN is_reconciled TO invalid_reconciled",
     "no such column: t.is_reconciled"),
    ("ALTER TABLE valuation_run_inputs RENAME COLUMN run_id TO invalid_run_id",
     "no such column: t.run_id"),
    ("""DROP TABLE hedge_relationships;
        CREATE TABLE hedge_relationships (
            hedge_relationship_id TEXT PRIMARY KEY, portfolio_id INTEGER)""",
     "incompatible type for hedge_relationships.portfolio_id"),
])
def test_unavailable_upstream_schema_retains_failed_run(empty_hedge_database, tmp_path, ddl, diagnostic):
    connection = empty_hedge_database
    connection.executescript(ddl)
    result = _schema_test_run(connection, tmp_path)
    assert result.run_status == "FAILED"
    assert diagnostic in result.issue
    _assert_schema_test_evidence(connection, _EVIDENCE_COUNTS)
    assert connection.execute(
        "SELECT control_name, status, evidence FROM hedge_optimisation_controls WHERE status='FAIL'"
    ).fetchone() == ("source_lineage", "FAIL", result.issue)
    assert connection.execute(
        "SELECT issue_code, evidence FROM hedge_optimisation_issues"
    ).fetchone() == ("source_lineage", result.issue)


def test_missing_upstream_record_remains_controlled(empty_hedge_database, tmp_path):
    connection = empty_hedge_database
    result = _schema_test_run(connection, tmp_path)
    assert result.run_status == "FAILED"
    assert result.issue == "Requested Stage 5D run is missing"
    _assert_schema_test_evidence(connection, _EVIDENCE_COUNTS)
    assert connection.execute(
        "SELECT control_name, status FROM hedge_optimisation_controls WHERE status='FAIL'"
    ).fetchone() == ("source_lineage", "FAIL")
