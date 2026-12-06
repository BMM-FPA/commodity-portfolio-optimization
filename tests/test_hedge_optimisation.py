import sqlite3

import numpy as np
import pytest

from commodity_analytics.hedge_optimisation import _Failure, _Solver, _positions
from commodity_analytics.historical_risk import calculate_var_es
from test_stage5j_config import mandate, universe


def test_lp_matches_fractional_tail_with_ties():
    item = {**universe()["instruments"][0], "measured": 5.0, "physical": 5.0}
    base = np.linspace(-100, 100, 782)
    hedge = np.zeros((782, 1))
    solver = _Solver([item], base, hedge, 1.0, mandate())
    solution, es, cost, gross = solver.solve()
    assert es == pytest.approx(calculate_var_es(base.tolist(), 0.99)[1])
    assert cost == pytest.approx(0, abs=1e-6)
    assert gross == pytest.approx(0, abs=1e-6)
    assert solution[0] - solution[1] == pytest.approx(0, abs=1e-6)


def test_lexicographic_direct_hedges_and_negative_es():
    first = {**universe()["instruments"][0], "instrument_id": "A", "measured": 5.0, "physical": 5.0,
             "transaction_cost_eur_per_mwh": "0"}
    second = {**first, "instrument_id": "B"}
    base = np.full(782, 100.0)
    hedge = np.full((782, 2), 1.0)
    solver = _Solver([first, second], base, hedge, 1.0, mandate())
    solution, es, cost, gross = solver.solve()
    assert es == pytest.approx(-100)
    assert cost == pytest.approx(0)
    assert gross == pytest.approx(0, abs=1e-6)
    assert solution[0] - solution[2] == pytest.approx(0, abs=1e-6)


def test_tie_break_prioritizes_earlier_instrument():
    first = {**universe()["instruments"][0], "instrument_id": "A", "measured": 5.0, "physical": 5.0,
             "transaction_cost_eur_per_mwh": "0"}
    second = {**first, "instrument_id": "B"}
    policy = mandate()
    policy["aggregate_trade_cap_mwh"] = "5"
    base = np.full(782, -100.0)
    hedge = np.full((782, 2), -1.0)
    solver = _Solver([first, second], base, hedge, 1.0, policy)
    solution, es, _, _ = solver.solve()
    assert es == pytest.approx(95)
    assert solution[0] - solution[2] == pytest.approx(-5, abs=1e-5)
    assert solution[1] - solution[3] == pytest.approx(0, abs=1e-5)


@pytest.mark.parametrize(
    ("physical", "measured", "lower", "upper", "expected_buy", "expected_sell"),
    [
        (15.0, 5.0, "-100", "10", 0.0, 5.0),
        (-15.0, -5.0, "-10", "100", 5.0, 0.0),
    ],
)
def test_outside_position_can_be_hedged_to_bound(
    physical, measured, lower, upper, expected_buy, expected_sell
):
    item = {
        **universe()["instruments"][0],
        "physical": physical,
        "measured": measured,
        "post_position_min_mwh": lower,
        "post_position_max_mwh": upper,
    }
    solver = _Solver([item], np.zeros(782), np.zeros((782, 1)), 1.0, mandate())
    solution, _, _, _ = solver.solve()
    assert solution[:2] == pytest.approx((expected_buy, expected_sell), abs=1e-6)
    post_position = physical + solution[0] - solution[1]
    bound = float(upper if physical > 0 else lower)
    assert post_position == pytest.approx(bound, abs=1e-6)


def test_outside_position_with_insufficient_capacity_is_solver_infeasible():
    item = {
        **universe()["instruments"][0],
        "physical": 15.0,
        "measured": 5.0,
        "sell_cap_mwh": "4",
        "post_position_max_mwh": "10",
    }
    solver = _Solver([item], np.zeros(782), np.zeros((782, 1)), 1.0, mandate())
    with pytest.raises(_Failure, match="kInfeasible") as error:
        solver.solve()
    assert error.value.control == "solver_status"
    assert solver.steps[0]["status"] == "HighsModelStatus.kInfeasible"


def test_existing_hedge_metadata_does_not_duplicate_position():
    connection = sqlite3.connect(":memory:")
    connection.executescript("""
        CREATE TABLE contracts (contract_id TEXT, portfolio_id TEXT);
        CREATE TABLE contract_delivery_periods
          (contract_id TEXT, delivery_month TEXT, quantity_mwh REAL, period_status TEXT);
        INSERT INTO contracts VALUES ('HEDGE', 'P');
        INSERT INTO contract_delivery_periods VALUES ('HEDGE', '2026-01-01', 5, 'PLANNED');
    """)
    contract = {
        "contract_id": "HEDGE", "contract_status": "OPEN", "risk_inclusion_flag": 1,
        "outcome_status": "VALUED", "direction": "SELL", "market_id": "APN",
        "hedge_designation": "ECONOMIC", "hedge_relationship_id": "H1",
    }
    positions = _positions(connection, {"portfolio_id": "P"}, [contract])
    assert positions[("APN", "2026-01-01")] == {"total": -5, "supported": -5, "unsupported": 0}
    connection.close()
