from datetime import datetime, timezone

from commodity_analytics.risk_controls import (
    RISK_CONTROL_NAMES,
    finalize_risk_controls,
)
from commodity_analytics.risk_models import HistoricalRiskControlRecord


def _control(name: str) -> HistoricalRiskControlRecord:
    return {
        "run_id": "RUN-1",
        "control_name": name,
        "dataset_name": "HISTORICAL_RISK",
        "severity": "BLOCKING",
        "expected_value": "valid",
        "observed_value": "pending",
        "status": "PASS",
        "exception_message": None,
        "checked_at": "2026-01-01T00:00:00+00:00",
    }


def test_stage5c_has_ten_named_blocking_controls():
    assert len(RISK_CONTROL_NAMES) == 10
    assert len(set(RISK_CONTROL_NAMES)) == 10


def test_finalize_risk_controls_records_metric_failures():
    controls = tuple(_control(name) for name in RISK_CONTROL_NAMES)
    timestamp = datetime(2026, 1, 2, tzinfo=timezone.utc).isoformat()

    finalized = finalize_risk_controls(
        controls,
        var_passed=False,
        es_passed=True,
        output_passed=False,
        checked_at=timestamp,
    )
    by_name = {control["control_name"]: control for control in finalized}

    assert by_name["var_quantile_reconciliation"]["status"] == "FAIL"
    assert by_name["var_quantile_reconciliation"]["exception_message"]
    assert by_name["es_tail_reconciliation"]["status"] == "PASS"
    assert by_name["risk_output_reconciliation"]["status"] == "FAIL"
    assert by_name["risk_output_reconciliation"]["checked_at"] == timestamp
    assert by_name["stage5b_run_eligibility"]["status"] == "PASS"
