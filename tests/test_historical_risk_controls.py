from datetime import datetime, timezone

import pytest

from commodity_analytics.risk_controls import (
    RISK_CONTROL_NAMES,
    _make_group_coverage,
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


def _coverage_fixture(outcomes, *, risk_inclusion_flag=1):
    dimensions = (
        ("PORTFOLIO", "PORT-1"),
        ("BOOK", "BOOK-1"),
        ("COMMODITY", "POWER"),
        ("MARKET", "APN"),
        ("DIRECTION", "BUY"),
        ("CONTRACT_STATUS", "OPEN"),
    )
    group_keys = tuple(dimensions)
    contract_exposures = []
    for index, outcome in enumerate(outcomes, start=1):
        contract_exposures.append(
            {
                "portfolio_id": "PORT-1",
                "book_id": "BOOK-1",
                "commodity": "POWER",
                "market_id": "APN",
                "direction": "BUY",
                "contract_status": "OPEN",
                "delivery_status": "PRE_DELIVERY",
                "outcome_status": outcome,
                "absolute_gross_mwh": 10.0,
                "valuation_inclusion_flag": 1,
                "source_risk_inclusion_flag": risk_inclusion_flag,
                "source_contract_status": "OPEN",
                "source_delivery_status": "PRE_DELIVERY",
                "contract_id": f"C-{index}",
            }
        )

    counts = {
        "VALUED": outcomes.count("VALUED"),
        "UNSUPPORTED": outcomes.count("UNSUPPORTED"),
        "BLOCKED": outcomes.count("BLOCKED"),
        "EXCLUDED": outcomes.count("EXCLUDED"),
    }
    aggregation_rows = [
        {
            "aggregation_level": level,
            "aggregation_key": key,
            "scenario_index": 1,
            "contract_count": len(outcomes),
            "valued_contract_count": counts["VALUED"],
            "unsupported_contract_count": counts["UNSUPPORTED"],
            "blocked_contract_count": counts["BLOCKED"],
            "excluded_contract_count": counts["EXCLUDED"],
        }
        for level, key in dimensions
    ]
    return group_keys, aggregation_rows, tuple(contract_exposures)


@pytest.mark.parametrize(
    ("outcomes", "risk_flag", "expected_status", "expected_reconciled"),
    [
        (["VALUED"], 1, "FULLY_MEASURED", True),
        (["VALUED", "UNSUPPORTED"], 1, "PARTIALLY_MEASURED", True),
        (["UNSUPPORTED"], 1, "UNSUPPORTED_ACTIVE", True),
        (["EXCLUDED"], 0, "EXCLUDED_INACTIVE", True),
        ([], 1, "NO_ACTIVE_EXPOSURE", True),
        (["BLOCKED"], 1, "BLOCKED", False),
        (["EXCLUDED"], 1, "BLOCKED", False),
        (["VALUED"], 0, "BLOCKED", False),
    ],
)
def test_group_coverage_classification(
    outcomes,
    risk_flag,
    expected_status,
    expected_reconciled,
):
    group_keys, aggregations, exposures = _coverage_fixture(
        outcomes,
        risk_inclusion_flag=risk_flag,
    )

    coverage, reconciles = _make_group_coverage(
        "RUN-1",
        group_keys,
        aggregations,
        exposures,
        expected_scenarios=1,
    )

    assert len(coverage) == 6
    assert {row.coverage_status for row in coverage} == {expected_status}
    assert reconciles is expected_reconciled
