import sqlite3
from pathlib import Path

import pytest

from commodity_analytics.limit_monitoring import _concentration, _contracts, _required, _required_datasets, _threshold
from commodity_analytics.stage5i_config import load_stage5i_config


@pytest.mark.parametrize(("amount", "band"), [
    (7.99, "BELOW_WARNING"),
    (8.0, "WARNING"),
    (9.99, "WARNING"),
    (10.0, "BREACH"),
    (11.99, "BREACH"),
    (12.0, "CRITICAL"),
])
def test_threshold_boundaries(amount, band):
    utilisation, actual = _threshold(
        amount, {"limit_amount": "10", "warning_fraction": "0.8", "critical_fraction": "1.2"},
    )
    assert utilisation == pytest.approx(amount / 10)
    assert actual == band


def test_obligations_require_only_their_dependency_closure():
    position = _required_datasets(_required({"GROSS_MWH"}))
    historical = _required_datasets(_required({"HISTORICAL_VAR"}))
    stress = _required_datasets(_required({"STRESS_LOSS"}))
    monte_carlo = _required_datasets(_required({"MONTE_CARLO_ES"}))
    assert len(position) == 19
    assert len(historical) == 30
    assert len(stress) == 47
    assert len(monte_carlo) == 56
    assert "historical_var_es" in historical
    assert "historical_var_es" not in stress
    assert "volatility_forecast_run_summary" not in stress
    assert "stress_scenario_run_summary" not in monte_carlo


def test_multiple_planned_periods_produce_one_unsupported_contract_position():
    connection = sqlite3.connect(":memory:")
    connection.executescript("""
        CREATE TABLE contracts (
            contract_id TEXT, portfolio_id TEXT, risk_inclusion_flag INTEGER,
            delivery_start_month TEXT, delivery_end_month TEXT
        );
        CREATE TABLE contract_exposures (
            run_id TEXT, contract_id TEXT, portfolio_id TEXT, contract_status TEXT,
            delivery_status TEXT, direction TEXT, outcome_status TEXT,
            buy_quantity_mwh REAL, sell_quantity_mwh REAL, net_mwh REAL, absolute_gross_mwh REAL
        );
        CREATE TABLE valuation_contract_results (
            run_id TEXT, contract_id TEXT, outcome_status TEXT, total_value_eur REAL, total_value_chf REAL
        );
        CREATE TABLE contract_delivery_periods (
            contract_id TEXT, delivery_month TEXT, quantity_mwh REAL, period_status TEXT
        );
        CREATE TABLE valuation_delivery_results (
            run_id TEXT, contract_id TEXT, delivery_month TEXT
        );
        INSERT INTO contracts VALUES ('U', 'P', 1, '2026-01-01', '2026-02-01');
        INSERT INTO contract_exposures VALUES ('R', 'U', 'P', 'OPEN', 'PRE_DELIVERY',
                                              'BUY', 'UNSUPPORTED', 30, 0, 30, 30);
        INSERT INTO valuation_contract_results VALUES ('R', 'U', 'UNSUPPORTED', NULL, NULL);
        INSERT INTO contract_delivery_periods VALUES ('U', '2026-01-01', 10, 'PLANNED');
        INSERT INTO contract_delivery_periods VALUES ('U', '2026-02-01', 20, 'PLANNED');
    """)
    try:
        rows = _contracts(
            connection,
            {"run_id": "R", "portfolio_id": "P", "valuation_date": "2025-12-31",
             "contract_exposure_count": 1, "selected_contract_count": 1},
            load_stage5i_config(Path(__file__).resolve().parents[1] / "config" / "stage5i.toml"),
        )
        assert len(rows) == 1
        assert rows[0]["absolute_gross_mwh"] == 30
    finally:
        connection.close()


def test_zero_and_partial_concentration_denominators_are_not_zero_utilisation():
    config = load_stage5i_config(Path(__file__).resolve().parents[1] / "config" / "stage5i.toml")
    assert _concentration(0, 0, "NO_ACTIVE_EXPOSURE", "NO_ACTIVE_EXPOSURE", config) == (
        "NO_ACTIVE_EXPOSURE", None, True,
    )
    assert _concentration(10, 100, "FULLY_MEASURED", "PARTIALLY_MEASURED", config) == (
        "PARTIALLY_MEASURED", None, False,
    )
