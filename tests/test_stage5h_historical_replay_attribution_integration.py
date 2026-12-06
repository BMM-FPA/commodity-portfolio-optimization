from datetime import datetime, timezone
from pathlib import Path
import sqlite3

import pytest

import commodity_analytics.historical_replay_pnl_attribution as attribution_engine
from commodity_analytics.historical_replay_pnl_attribution import (
    run_historical_replay_pnl_attribution,
)
from commodity_analytics.parametric_risk import run_parametric_risk
from commodity_analytics.stage5d_config import load_stage5d_config
from commodity_analytics.stage5h_historical_replay_attribution_config import (
    load_stage5h_config,
)
from test_stage5d_config import CONFIGS
from test_stage5d_integration import RUN_ID, ready_database

ROOT = Path(__file__).resolve().parents[1]
STAGE5H_CONFIG = ROOT / "config" / "stage5h_historical_replay_attribution.toml"
STAGE5H_MIGRATION = ROOT / "sql" / "sqlite" / "014_historical_replay_pnl_attribution.sql"


@pytest.fixture(scope="module")
def attribution_database(ready_database):
    connection = ready_database
    connection.executescript(STAGE5H_MIGRATION.read_text(encoding="utf-8"))
    stage5d = load_stage5d_config(*CONFIGS)
    source = run_parametric_risk(
        connection, "PARAM-5H", RUN_ID, RUN_ID, RUN_ID, RUN_ID, stage5d,
    )
    assert source.run_status == "SUCCESS"
    return connection


def _config():
    return load_stage5h_config(STAGE5H_CONFIG, *CONFIGS)


def test_successful_run_persists_factor_attribution_and_reconciliation(attribution_database):
    connection = attribution_database
    config = _config()
    sensitivity_before = connection.execute(
        """SELECT coefficient_eur FROM parametric_group_sensitivities
           WHERE parametric_run_id = 'PARAM-5H' AND aggregation_level = 'PORTFOLIO'
             AND aggregation_key = ? AND factor_id = 'APN:1'""",
        (config.stage5d.stage5c.portfolio_id,),
    ).fetchone()
    result = run_historical_replay_pnl_attribution(
        connection, "HIST-ATTR-1", "PARAM-5H", config,
        completed_at=datetime(2026, 12, 6, tzinfo=timezone.utc),
    )
    controls = connection.execute(
        """SELECT control_name, status, observed_value
           FROM historical_replay_pnl_attribution_control_results
           WHERE attribution_run_id = 'HIST-ATTR-1' AND status = 'FAIL'
           ORDER BY control_name"""
    ).fetchall()
    assert (result.run_status, result.coverage_status, result.is_reconciled) == (
        "SUCCESS", "PARTIAL", True,
    ), controls
    counts = connection.execute(
        """SELECT input_count, coverage_count, factor_contribution_count,
                  group_component_count, aggregation_reconciliation_count,
                  investigation_count, control_count, failed_control_count,
                  counts_reconcile
           FROM historical_replay_pnl_attribution_run_reconciliation
           WHERE attribution_run_id = 'HIST-ATTR-1'"""
    ).fetchone()
    assert counts == (36, 18, 1_365_372, 14_076, 7_820, 0, 14, 0, 1)

    fx_row = connection.execute(
        """SELECT factor_type, factor_return, sensitivity_eur, sensitivity_chf,
                  commodity_contribution_eur, commodity_contribution_chf,
                  fx_contribution_eur, fx_contribution_chf, contribution_eur, contribution_chf
           FROM historical_replay_pnl_attribution_factor_contributions
           WHERE attribution_run_id = 'HIST-ATTR-1' AND scenario_index = 1
             AND aggregation_level = 'PORTFOLIO' AND aggregation_key = ?
             AND factor_id = 'EUR_CHF'""",
        (config.stage5d.stage5c.portfolio_id,),
    ).fetchone()
    assert fx_row[0] == "FX"
    assert fx_row[2] == 0
    assert fx_row[4:7] == (0, 0, 0)
    assert fx_row[7] == pytest.approx(fx_row[3] * fx_row[1])
    assert fx_row[8] == 0
    assert fx_row[9] == fx_row[7]

    unsupported_count = connection.execute(
        """SELECT COUNT(*) FROM historical_replay_pnl_attribution_factor_contributions
           WHERE attribution_run_id = 'HIST-ATTR-1'
             AND coverage_status = 'UNSUPPORTED_ACTIVE'
             AND factor_return IS NULL AND sensitivity_eur IS NULL
             AND sensitivity_chf IS NULL AND contribution_eur IS NULL
             AND contribution_chf IS NULL"""
    ).fetchone()[0]
    assert unsupported_count > 0
    component = connection.execute(
        """SELECT authoritative_pnl_eur, authoritative_pnl_chf,
                  commodity_pnl_eur, commodity_pnl_chf, fx_pnl_eur, fx_pnl_chf,
                  interaction_pnl_eur, interaction_pnl_chf,
                  residual_pnl_eur, residual_pnl_chf,
                  attributed_total_eur, attributed_total_chf
           FROM historical_replay_pnl_attribution_group_components
           WHERE attribution_run_id = 'HIST-ATTR-1' AND scenario_index = 1
             AND aggregation_level = 'PORTFOLIO' AND aggregation_key = ?""",
        (config.stage5d.stage5c.portfolio_id,),
    ).fetchone()
    assert component[0] == pytest.approx(component[2] + component[4] + component[6] + component[8])
    assert component[1] == pytest.approx(component[3] + component[5] + component[7] + component[9])
    assert component[0] == pytest.approx(component[10])
    assert component[1] == pytest.approx(component[11])
    factor_totals = connection.execute(
        """SELECT SUM(commodity_contribution_eur), SUM(fx_contribution_eur),
                  SUM(commodity_contribution_chf), SUM(fx_contribution_chf)
           FROM historical_replay_pnl_attribution_factor_contributions
           WHERE attribution_run_id = 'HIST-ATTR-1' AND scenario_index = 1
             AND aggregation_level = 'PORTFOLIO' AND aggregation_key = ?""",
        (config.stage5d.stage5c.portfolio_id,),
    ).fetchone()
    assert factor_totals == pytest.approx((
        component[2], component[4], component[3], component[5],
    ))
    assert "interaction_pnl_chf" not in {
        row[1] for row in connection.execute(
            "PRAGMA table_info(historical_replay_pnl_attribution_factor_contributions)"
        )
    }
    assert connection.execute(
        """SELECT COUNT(*) FROM historical_replay_pnl_attribution_aggregation_reconciliation
           WHERE attribution_run_id = 'HIST-ATTR-1' AND reconciliation_status = 'PASS'"""
    ).fetchone()[0] == 7_820
    assert connection.execute(
        """SELECT coefficient_eur FROM parametric_group_sensitivities
           WHERE parametric_run_id = 'PARAM-5H' AND aggregation_level = 'PORTFOLIO'
             AND aggregation_key = ? AND factor_id = 'APN:1'""",
        (config.stage5d.stage5c.portfolio_id,),
    ).fetchone() == sensitivity_before
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        connection.execute(
            """DELETE FROM historical_replay_pnl_attribution_factor_contributions
               WHERE attribution_run_id = 'HIST-ATTR-1' AND scenario_index = 1
                 AND aggregation_level = 'PORTFOLIO' AND aggregation_key = ?
                 AND factor_id = 'APN:1'""",
            (config.stage5d.stage5c.portfolio_id,),
        )
    connection.rollback()
    with pytest.raises(ValueError, match="expected rerun_version 1"):
        run_historical_replay_pnl_attribution(
            connection, "HIST-ATTR-DUP", "PARAM-5H", config,
        )


def test_failed_preflight_keeps_36_provenance_and_no_outputs(attribution_database):
    connection = attribution_database
    result = run_historical_replay_pnl_attribution(
        connection, "HIST-ATTR-MISSING", "NO-PARAMETRIC-RUN", _config(),
    )
    assert result.run_status == "FAILED"
    counts = connection.execute(
        """SELECT input_count, coverage_count, factor_contribution_count,
                  group_component_count, aggregation_reconciliation_count,
                  control_count, failed_control_count, counts_reconcile
           FROM historical_replay_pnl_attribution_run_reconciliation
           WHERE attribution_run_id = 'HIST-ATTR-MISSING'"""
    ).fetchone()
    assert counts == (36, 0, 0, 0, 0, 14, 14, 1)
    assert connection.execute(
        """SELECT COUNT(*) FROM historical_replay_pnl_attribution_inputs
           WHERE attribution_run_id = 'HIST-ATTR-MISSING'
             AND presence_status = 'NOT_EVALUATED'
             AND record_count IS NULL AND content_fingerprint IS NULL"""
    ).fetchone()[0] == 36


def test_changed_stage5b_input_blocks_publication(attribution_database):
    connection = attribution_database
    config = _config()
    valuation_date, market_id, delivery_month, original_price = connection.execute(
        """SELECT valuation_date, market_id, delivery_month, forward_price_eur_mwh
           FROM forward_curves
           WHERE valuation_date = ? AND market_id = 'APN' AND curve_rank = 1""",
        (config.stage5d.stage5c.valuation_date.isoformat(),),
    ).fetchone()
    connection.execute(
        """UPDATE forward_curves SET forward_price_eur_mwh = ?
           WHERE valuation_date = ? AND market_id = ? AND delivery_month = ?""",
        (original_price + 1.0, valuation_date, market_id, delivery_month),
    )
    connection.commit()
    try:
        latest = connection.execute(
            """SELECT MAX(rerun_version) FROM historical_replay_pnl_attribution_run_summary
               WHERE requested_parametric_run_id = 'PARAM-5H'
                 AND configuration_hash = ? AND run_status = 'SUCCESS'""",
            (config.configuration_hash,),
        ).fetchone()[0]
        rerun_version = 0 if latest is None else int(latest) + 1
        failed = run_historical_replay_pnl_attribution(
            connection, "HIST-ATTR-CHANGED-SOURCE", "PARAM-5H", config,
            rerun_version=rerun_version,
            rerun_reason=None if rerun_version == 0 else "changed source test",
        )
        assert failed.run_status == "FAILED"
        assert connection.execute(
            """SELECT status FROM historical_replay_pnl_attribution_control_results
               WHERE attribution_run_id = 'HIST-ATTR-CHANGED-SOURCE'
                 AND control_name = 'input_provenance_integrity'"""
        ).fetchone() == ("FAIL",)
        assert connection.execute(
            """SELECT COUNT(*) FROM historical_replay_pnl_attribution_group_components
               WHERE attribution_run_id = 'HIST-ATTR-CHANGED-SOURCE'"""
        ).fetchone()[0] == 0
    finally:
        connection.execute(
            """UPDATE forward_curves SET forward_price_eur_mwh = ?
               WHERE valuation_date = ? AND market_id = ? AND delivery_month = ?""",
            (original_price, valuation_date, market_id, delivery_month),
        )
        connection.commit()


def test_residual_breach_is_preserved_without_normal_outputs(attribution_database, monkeypatch):
    connection = attribution_database
    config = _config()
    exposure = connection.execute(
        """SELECT portfolio_id, book_id, commodity, market_id, direction, contract_status
           FROM contract_exposures WHERE run_id = ? AND outcome_status = 'VALUED'
           ORDER BY contract_id LIMIT 1""",
        (RUN_ID,),
    ).fetchone()
    assert exposure is not None
    portfolio, book, commodity, market, direction, contract_status = exposure
    adjustments = {
        ("PORTFOLIO", str(portfolio)),
        ("BOOK", str(book)),
        ("COMMODITY", str(commodity)),
        ("MARKET", str(market)),
        ("DIRECTION", str(direction)),
        ("CONTRACT_STATUS", str(contract_status)),
    }
    original_loader = attribution_engine._load_authoritative_aggregations

    def adjusted_authoritative(connection, replay_run_id, coverage):
        rows = original_loader(connection, replay_run_id, coverage)
        for level, key in adjustments:
            row = rows[(1, level, key)]
            row["pnl_eur"] = float(row["pnl_eur"]) + 1.0
            row["pnl_chf"] = float(row["pnl_chf"]) + 1.0
        return rows

    monkeypatch.setattr(
        attribution_engine, "_load_authoritative_aggregations", adjusted_authoritative,
    )
    monkeypatch.setattr(attribution_engine, "_close", lambda left, right, config: True)
    latest = connection.execute(
        """SELECT MAX(rerun_version) FROM historical_replay_pnl_attribution_run_summary
           WHERE requested_parametric_run_id = 'PARAM-5H'
             AND configuration_hash = ? AND run_status = 'SUCCESS'""",
        (config.configuration_hash,),
    ).fetchone()[0]
    rerun_version = 0 if latest is None else int(latest) + 1
    failed = run_historical_replay_pnl_attribution(
        connection, "HIST-ATTR-RESIDUAL", "PARAM-5H", config,
        rerun_version=rerun_version,
        rerun_reason=None if rerun_version == 0 else "residual evidence test",
    )
    assert failed.run_status == "FAILED"
    assert connection.execute(
        """SELECT COUNT(*) FROM historical_replay_pnl_attribution_residual_investigations
           WHERE attribution_run_id = 'HIST-ATTR-RESIDUAL'"""
    ).fetchone()[0] > 0
    assert connection.execute(
        """SELECT COUNT(*) FROM historical_replay_pnl_attribution_group_coverage
           WHERE attribution_run_id = 'HIST-ATTR-RESIDUAL'"""
    ).fetchone()[0] == 0
    assert connection.execute(
        """SELECT COUNT(*) FROM historical_replay_pnl_attribution_factor_contributions
           WHERE attribution_run_id = 'HIST-ATTR-RESIDUAL'"""
    ).fetchone()[0] == 0
    assert connection.execute(
        """SELECT COUNT(*) FROM historical_replay_pnl_attribution_group_components
           WHERE attribution_run_id = 'HIST-ATTR-RESIDUAL'"""
    ).fetchone()[0] == 0
    assert connection.execute(
        """SELECT COUNT(*) FROM historical_replay_pnl_attribution_aggregation_reconciliation
           WHERE attribution_run_id = 'HIST-ATTR-RESIDUAL'"""
    ).fetchone()[0] == 0
    assert connection.execute(
        """SELECT status FROM historical_replay_pnl_attribution_control_results
           WHERE attribution_run_id = 'HIST-ATTR-RESIDUAL'
             AND control_name = 'residual_tolerance_and_investigation'"""
    ).fetchone() == ("FAIL",)
    evidence_key = connection.execute(
        """SELECT scenario_index, aggregation_level, aggregation_key, currency
           FROM historical_replay_pnl_attribution_residual_investigations
           WHERE attribution_run_id = 'HIST-ATTR-RESIDUAL' LIMIT 1"""
    ).fetchone()
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        connection.execute(
            """UPDATE historical_replay_pnl_attribution_residual_investigations
               SET evidence = 'changed'
               WHERE attribution_run_id = 'HIST-ATTR-RESIDUAL' AND scenario_index = ?
                 AND aggregation_level = ? AND aggregation_key = ? AND currency = ?""",
            evidence_key,
        )
    connection.rollback()
