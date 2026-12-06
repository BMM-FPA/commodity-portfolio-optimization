import json
import sqlite3
from pathlib import Path

import pytest

from commodity_analytics.limit_monitoring import run_limit_monitoring
from commodity_analytics.stage5i_config import load_stage5i_config
from commodity_analytics.parametric_risk import run_parametric_risk
from commodity_analytics.stage5d_config import load_stage5d_config
from commodity_analytics.stage5g_config import load_stage5g_config
from commodity_analytics.stress_scenario_analysis import run_stress_scenario_analysis
from commodity_analytics.stage5e_config import load_stage5e_config
from commodity_analytics.stage5f_config import load_stage5f_config
from commodity_analytics.volatility_forecast import run_volatility_forecast
from commodity_analytics.monte_carlo_risk import run_monte_carlo_risk
from test_stage5d_config import CONFIGS
from test_stage5d_integration import RUN_ID, ready_database
from test_stage5i_config import catalogue, manifest


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def monitoring_database(ready_database):
    connection = ready_database
    for path in sorted((ROOT / "sql" / "sqlite").glob("01[1-5]*.sql")):
        connection.executescript(path.read_text(encoding="utf-8"))
    return connection


def test_position_only_includes_known_unsupported_quantities(monitoring_database, tmp_path):
    connection = monitoring_database
    manifest_path = tmp_path / "manifest.json"
    catalogue_path = tmp_path / "catalogue.json"
    manifest_path.write_text(json.dumps(manifest()), encoding="utf-8")
    catalogue_path.write_text(json.dumps(catalogue()), encoding="utf-8")
    result = run_limit_monitoring(
        connection, "LIMIT-POSITION", stage5a_run_id=RUN_ID,
        config=load_stage5i_config(ROOT / "config" / "stage5i.toml"),
        obligation_manifest_path=manifest_path, limit_catalogue_path=catalogue_path,
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    assert result.run_status == "SUCCESS"
    row = connection.execute("""
        SELECT measure_value, coverage_status, evaluation_status
        FROM limit_monitoring_results WHERE limit_monitoring_run_id = 'LIMIT-POSITION'
    """).fetchone()
    assert row == (55.0, "FULLY_MEASURED", "EVALUATED")
    assert connection.execute("""
        SELECT COUNT(*) FROM limit_monitoring_inputs WHERE limit_monitoring_run_id = 'LIMIT-POSITION'
          AND presence_status = 'NOT_REQUIRED'
    """).fetchone()[0] == 46
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        connection.execute("""
            UPDATE limit_monitoring_results SET measure_value = 0
            WHERE limit_monitoring_run_id = 'LIMIT-POSITION'
        """)
    connection.rollback()
    duplicate = run_limit_monitoring(
        connection, "LIMIT-POSITION-DUPLICATE", stage5a_run_id=RUN_ID,
        config=load_stage5i_config(ROOT / "config" / "stage5i.toml"),
        obligation_manifest_path=manifest_path, limit_catalogue_path=catalogue_path,
        monitoring_cutoff_utc="2026-01-01T00:00Z",
    )
    assert duplicate.run_status == "FAILED"
    rerun = run_limit_monitoring(
        connection, "LIMIT-POSITION-RERUN", stage5a_run_id=RUN_ID,
        config=load_stage5i_config(ROOT / "config" / "stage5i.toml"),
        obligation_manifest_path=manifest_path, limit_catalogue_path=catalogue_path,
        monitoring_cutoff_utc="2026-01-01T00:00:00Z", rerun_version=1, rerun_reason="synthetic test",
    )
    assert rerun.run_status == "SUCCESS"


def test_missing_manifest_retains_failure_evidence(monitoring_database, tmp_path):
    result = run_limit_monitoring(
        monitoring_database, "LIMIT-MISSING", stage5a_run_id=RUN_ID,
        config=load_stage5i_config(ROOT / "config" / "stage5i.toml"),
        obligation_manifest_path=tmp_path / "missing.json", limit_catalogue_path=None,
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    assert result.run_status == "FAILED"
    assert monitoring_database.execute("""
        SELECT input_count, control_count, obligation_count, result_count, event_count, issue_count
        FROM limit_monitoring_run_reconciliation WHERE limit_monitoring_run_id = 'LIMIT-MISSING'
    """).fetchone() == (65, 15, 0, 0, 0, 1)


def _artifacts(tmp_path, metric, method, unit, currency, *, level="PORTFOLIO", key="PORT-SYN-CHF-001",
               confidence=None, scenario=None, catalog_version=None, catalog_fingerprint=None):
    obligations, limits = manifest(), catalogue()
    selector = obligations["obligations"][0]["selector"]
    selector.update(
        metric=metric, source_method=method, unit=unit, currency=currency,
        aggregation_level=level, aggregation_key=key, confidence_bps=confidence,
        scenario_id=scenario, stress_catalog_version=catalog_version,
        stress_catalog_fingerprint=catalog_fingerprint,
    )
    limits["definitions"][0]["selector"] = selector.copy()
    limits["definitions"][0]["limit_amount"] = "0.000000000001"
    manifest_path, catalogue_path = tmp_path / "manifest.json", tmp_path / "catalogue.json"
    manifest_path.write_text(json.dumps(obligations), encoding="utf-8")
    catalogue_path.write_text(json.dumps(limits), encoding="utf-8")
    return manifest_path, catalogue_path


def test_fully_measured_threshold_crossing_is_a_qualified_event(monitoring_database, tmp_path):
    paths = _artifacts(tmp_path, "GROSS_MWH", "STAGE5A", "MWh", None)
    result = run_limit_monitoring(
        monitoring_database, "LIMIT-POSITION-BREACH", stage5a_run_id=RUN_ID,
        config=load_stage5i_config(ROOT / "config" / "stage5i.toml"),
        obligation_manifest_path=paths[0], limit_catalogue_path=paths[1],
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    assert result.run_status == "SUCCESS"
    assert monitoring_database.execute("""
        SELECT e.event_type, r.evaluation_status, r.threshold_band
        FROM limit_monitoring_events e JOIN limit_monitoring_results r
          USING (limit_monitoring_run_id, obligation_id)
        WHERE e.limit_monitoring_run_id = 'LIMIT-POSITION-BREACH'
    """).fetchone() == ("CRITICAL_OBSERVATION", "EVALUATED", "CRITICAL")


def test_historical_unsupported_is_indeterminate(monitoring_database, tmp_path):
    paths = _artifacts(
        tmp_path, "HISTORICAL_VAR", "HISTORICAL", "CHF", "CHF", confidence=9900,
        level="BOOK", key="BOOK-STRUCTURED-OPTIONALITY",
    )
    result = run_limit_monitoring(
        monitoring_database, "LIMIT-HIST", stage5a_run_id=RUN_ID, historical_risk_run_id=RUN_ID,
        config=load_stage5i_config(ROOT / "config" / "stage5i.toml"),
        obligation_manifest_path=paths[0], limit_catalogue_path=paths[1],
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    assert result.run_status == "SUCCESS"
    assert monitoring_database.execute("""
        SELECT evaluation_status, measure_value, utilisation, threshold_band
        FROM limit_monitoring_results WHERE limit_monitoring_run_id = 'LIMIT-HIST'
    """).fetchone() == ("INDETERMINATE_UNSUPPORTED", None, None, None)


def test_stress_partial_result_and_event(monitoring_database, tmp_path):
    connection = monitoring_database
    stage5d = load_stage5d_config(*CONFIGS)
    if connection.execute("SELECT 1 FROM parametric_risk_run_summary WHERE parametric_run_id = 'PARAM-LIMIT'").fetchone() is None:
        assert run_parametric_risk(connection, "PARAM-LIMIT", RUN_ID, RUN_ID, RUN_ID, RUN_ID, stage5d).run_status == "SUCCESS"
    stage5g = load_stage5g_config(ROOT / "config" / "stage5g.toml", *CONFIGS)
    assert run_stress_scenario_analysis(connection, "STRESS-LIMIT", "PARAM-LIMIT", stage5g).run_status == "SUCCESS"
    version, fingerprint = connection.execute("""
        SELECT catalog_version, catalog_fingerprint FROM stress_scenario_run_summary
        WHERE stress_scenario_run_id = 'STRESS-LIMIT'
    """).fetchone()
    paths = _artifacts(
        tmp_path, "STRESS_LOSS", "STRESS", "CHF", "CHF",
        scenario="PARALLEL_COMMODITY_DOWN_20", catalog_version=version, catalog_fingerprint=fingerprint,
    )
    result = run_limit_monitoring(
        connection, "LIMIT-STRESS", stage5a_run_id=RUN_ID, historical_risk_run_id=RUN_ID,
        parametric_run_id="PARAM-LIMIT", stress_scenario_run_id="STRESS-LIMIT",
        config=load_stage5i_config(ROOT / "config" / "stage5i.toml"),
        obligation_manifest_path=paths[0], limit_catalogue_path=paths[1],
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    if result.run_status != "SUCCESS":
        print(connection.execute("""
            SELECT control_name, evidence FROM limit_monitoring_control_results
            WHERE limit_monitoring_run_id = 'LIMIT-STRESS' AND status = 'FAIL'
        """).fetchall())
    assert result.run_status == "SUCCESS"
    row = connection.execute("""
        SELECT evaluation_status, threshold_band, subset_band, source_stressed_pnl, monitored_stress_loss
        FROM limit_monitoring_results WHERE limit_monitoring_run_id = 'LIMIT-STRESS'
    """).fetchone()
    assert row[0] == "INDETERMINATE_PARTIAL"
    assert row[1] is None
    assert row[3] < 0 and row[4] == pytest.approx(-row[3])
    assert connection.execute("""
        SELECT event_type FROM limit_monitoring_events WHERE limit_monitoring_run_id = 'LIMIT-STRESS'
    """).fetchone() == ("MEASURED_SUBSET_OBSERVATION",)
    paths = _artifacts(
        tmp_path, "STRESS_LOSS", "STRESS", "CHF", "CHF",
        scenario="PARALLEL_COMMODITY_UP_20", catalog_version=version, catalog_fingerprint=fingerprint,
    )
    gain = run_limit_monitoring(
        connection, "LIMIT-STRESS-GAIN", stage5a_run_id=RUN_ID, historical_risk_run_id=RUN_ID,
        parametric_run_id="PARAM-LIMIT", stress_scenario_run_id="STRESS-LIMIT",
        config=load_stage5i_config(ROOT / "config" / "stage5i.toml"),
        obligation_manifest_path=paths[0], limit_catalogue_path=paths[1],
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    assert gain.run_status == "SUCCESS"
    pnl, signed_loss, monitored_loss = connection.execute("""
        SELECT source_stressed_pnl, source_stress_loss, monitored_stress_loss
        FROM limit_monitoring_results WHERE limit_monitoring_run_id = 'LIMIT-STRESS-GAIN'
    """).fetchone()
    assert pnl > 0 and signed_loss == pytest.approx(-pnl) and monitored_loss == 0
    original = connection.execute("""
        SELECT pnl_eur FROM pnl_aggregations WHERE run_id = ? AND scenario_index = 1
          AND aggregation_level = 'PORTFOLIO'
    """, (RUN_ID,)).fetchone()[0]
    connection.execute("""
        UPDATE pnl_aggregations SET pnl_eur = pnl_eur + 1
        WHERE run_id = ? AND scenario_index = 1 AND aggregation_level = 'PORTFOLIO'
    """, (RUN_ID,))
    connection.commit()
    try:
        changed = run_limit_monitoring(
            connection, "LIMIT-CHANGED-SOURCE", stage5a_run_id=RUN_ID, historical_risk_run_id=RUN_ID,
            parametric_run_id="PARAM-LIMIT", stress_scenario_run_id="STRESS-LIMIT",
            config=load_stage5i_config(ROOT / "config" / "stage5i.toml"),
            obligation_manifest_path=paths[0], limit_catalogue_path=paths[1],
            monitoring_cutoff_utc="2026-01-01T00:00:00Z", rerun_version=1,
            rerun_reason="synthetic source integrity test",
        )
        assert changed.run_status == "FAILED"
        assert connection.execute("""
            SELECT status FROM limit_monitoring_control_results WHERE limit_monitoring_run_id = 'LIMIT-CHANGED-SOURCE'
              AND control_name = 'input_provenance_integrity'
        """).fetchone() == ("FAIL",)
    finally:
        connection.execute("""
            UPDATE pnl_aggregations SET pnl_eur = ?
            WHERE run_id = ? AND scenario_index = 1 AND aggregation_level = 'PORTFOLIO'
        """, (original, RUN_ID))
        connection.commit()


def test_monte_carlo_requires_and_reconciles_forecast_lineage(monitoring_database, tmp_path):
    connection = monitoring_database
    if connection.execute("SELECT 1 FROM parametric_risk_run_summary WHERE parametric_run_id = 'PARAM-LIMIT'").fetchone() is None:
        assert run_parametric_risk(
            connection, "PARAM-LIMIT", RUN_ID, RUN_ID, RUN_ID, RUN_ID, load_stage5d_config(*CONFIGS),
        ).run_status == "SUCCESS"
    stage5e_path = ROOT / "config" / "stage5e.toml"
    stage5f_path = ROOT / "config" / "stage5f.toml"
    stage5e = load_stage5e_config(stage5e_path, *CONFIGS)
    assert run_volatility_forecast(connection, "VOL-LIMIT", "PARAM-LIMIT", stage5e).run_status == "SUCCESS"
    stage5f = load_stage5f_config(stage5f_path, stage5e_path, *CONFIGS)
    assert run_monte_carlo_risk(connection, "MC-LIMIT", "VOL-LIMIT", stage5f).run_status == "SUCCESS"
    paths = _artifacts(tmp_path, "MONTE_CARLO_VAR", "MONTE_CARLO", "CHF", "CHF", confidence=9900)
    result = run_limit_monitoring(
        connection, "LIMIT-MC", stage5a_run_id=RUN_ID, historical_risk_run_id=RUN_ID,
        parametric_run_id="PARAM-LIMIT", volatility_run_id="VOL-LIMIT", monte_carlo_run_id="MC-LIMIT",
        config=load_stage5i_config(ROOT / "config" / "stage5i.toml"),
        obligation_manifest_path=paths[0], limit_catalogue_path=paths[1],
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    if result.run_status != "SUCCESS":
        print(connection.execute("""
            SELECT control_name, evidence FROM limit_monitoring_control_results
            WHERE limit_monitoring_run_id = 'LIMIT-MC' AND status = 'FAIL'
        """).fetchall())
    assert result.run_status == "SUCCESS"
    assert connection.execute("""
        SELECT evaluation_status, threshold_band FROM limit_monitoring_results
        WHERE limit_monitoring_run_id = 'LIMIT-MC'
    """).fetchone() == ("INDETERMINATE_PARTIAL", None)


def test_missing_definition_and_source_keep_evidence(monitoring_database, tmp_path):
    obligations, limits = manifest(), catalogue()
    limits["definitions"] = []
    paths = (tmp_path / "manifest.json", tmp_path / "catalogue.json")
    paths[0].write_text(json.dumps(obligations), encoding="utf-8")
    paths[1].write_text(json.dumps(limits), encoding="utf-8")
    kwargs = dict(
        config=load_stage5i_config(ROOT / "config" / "stage5i.toml"),
        obligation_manifest_path=paths[0], limit_catalogue_path=paths[1],
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    failed = run_limit_monitoring(monitoring_database, "LIMIT-NO-DEF", stage5a_run_id=RUN_ID, **kwargs)
    assert failed.run_status == "FAILED"
    assert monitoring_database.execute("""
        SELECT issue_code FROM limit_monitoring_definition_issues
        WHERE limit_monitoring_run_id = 'LIMIT-NO-DEF'
    """).fetchone() == ("MISSING_DEFINITION",)
    assert monitoring_database.execute("""
        SELECT obligation_count, definition_count, coverage_count, result_count, event_count
        FROM limit_monitoring_run_reconciliation WHERE limit_monitoring_run_id = 'LIMIT-NO-DEF'
    """).fetchone() == (0, 0, 0, 0, 0)
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        monitoring_database.execute("""
            UPDATE limit_monitoring_definition_issues SET evidence = 'changed'
            WHERE limit_monitoring_run_id = 'LIMIT-NO-DEF'
        """)
    monitoring_database.rollback()
    missing = run_limit_monitoring(monitoring_database, "LIMIT-NO-SOURCE", stage5a_run_id="MISSING", **kwargs)
    assert missing.run_status == "FAILED"
    assert monitoring_database.execute("""
        SELECT presence_status, record_count, content_fingerprint
        FROM limit_monitoring_inputs WHERE limit_monitoring_run_id = 'LIMIT-NO-SOURCE'
          AND dataset_name = 'exposure_run_summary'
    """).fetchone() == ("MISSING", None, None)


def test_partial_concentration_does_not_compute_ratio(monitoring_database, tmp_path):
    paths = _artifacts(
        tmp_path, "MTM_CONCENTRATION", "STAGE5A", "FRACTION", "CHF",
        level="BOOK", key="BOOK-STRATEGIC-FORWARD",
    )
    result = run_limit_monitoring(
        monitoring_database, "LIMIT-CONCENTRATION", stage5a_run_id=RUN_ID,
        config=load_stage5i_config(ROOT / "config" / "stage5i.toml"),
        obligation_manifest_path=paths[0], limit_catalogue_path=paths[1],
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    assert result.run_status == "SUCCESS"
    assert monitoring_database.execute("""
        SELECT coverage_status, denominator_coverage_status, evaluation_status, measure_value, utilisation
        FROM limit_monitoring_results WHERE limit_monitoring_run_id = 'LIMIT-CONCENTRATION'
    """).fetchone() == ("FULLY_MEASURED", "PARTIALLY_MEASURED", "INDETERMINATE_PARTIAL", None, None)


@pytest.mark.parametrize(("problem", "expected"), [
    ("expired", "EXPIRED_DEFINITION"),
    ("unapproved", "UNAPPROVED_DEFINITION"),
    ("conflicting", "CONFLICTING_DEFINITIONS"),
])
def test_invalid_definitions_retain_issue_without_normal_outputs(monitoring_database, tmp_path, problem, expected):
    obligations, limits = manifest(), catalogue()
    definition = limits["definitions"][0]
    if problem == "expired":
        definition["expiry_date"] = "2025-01-02"
    elif problem == "unapproved":
        definition["approved_at"] = "2026-01-02T00:00:00Z"
    else:
        limits["definitions"].append({**definition, "limit_id": "OTHER-LIMIT"})
    paths = (tmp_path / "manifest.json", tmp_path / "catalogue.json")
    paths[0].write_text(json.dumps(obligations), encoding="utf-8")
    paths[1].write_text(json.dumps(limits), encoding="utf-8")
    run_id = f"LIMIT-{problem.upper()}"
    result = run_limit_monitoring(
        monitoring_database, run_id, stage5a_run_id=RUN_ID,
        config=load_stage5i_config(ROOT / "config" / "stage5i.toml"),
        obligation_manifest_path=paths[0], limit_catalogue_path=paths[1],
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    assert result.run_status == "FAILED"
    assert monitoring_database.execute("""
        SELECT issue_code FROM limit_monitoring_definition_issues WHERE limit_monitoring_run_id = ?
    """, (run_id,)).fetchone() == (expected,)
    assert monitoring_database.execute("""
        SELECT input_count, control_count, obligation_count, definition_count, coverage_count,
               result_count, event_count, counts_reconcile
        FROM limit_monitoring_run_reconciliation WHERE limit_monitoring_run_id = ?
    """, (run_id,)).fetchone() == (65, 15, 0, 0, 0, 0, 0, 1)
