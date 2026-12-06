import sqlite3

import pytest

from commodity_analytics.hedge_optimisation import run_hedge_optimisation
from commodity_analytics.stage5j_config import load_stage5j_config
from test_stage5d_integration import ready_database
from test_stage5j_config import ROOT
from test_stage5j_integration import hedge_database


def test_completed_failure_evidence_is_immutable(hedge_database, tmp_path):
    result = run_hedge_optimisation(
        hedge_database, "HEDGE-SCHEMA", parametric_run_id="PARAM-5J",
        config=load_stage5j_config(ROOT / "config" / "stage5j.toml"),
        synthetic_universe_path=tmp_path / "missing.json", optimisation_mandate_path=None,
        monitoring_cutoff_utc="2026-01-01T00:00:00Z",
    )
    assert result.run_status == "FAILED"
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        hedge_database.execute("""
            UPDATE hedge_optimisation_inputs SET status_reason='altered'
            WHERE hedge_optimisation_run_id='HEDGE-SCHEMA'
        """)
    hedge_database.rollback()
