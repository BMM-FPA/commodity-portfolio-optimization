import math

import pytest

from commodity_analytics.historical_risk import calculate_var_es


def test_nearest_rank_var_and_fractional_tail_es():
    # Losses sort to [-20, 50, 100]; 50% VaR is rank two and the 1.5-loss
    # tail averages the worst loss and half of the next-worst loss.
    var_loss, es_loss, boundary_pnl, tail_mean_pnl, tail_mass = calculate_var_es(
        [-100.0, -50.0, 20.0],
        0.5,
    )

    assert var_loss == 50.0
    assert es_loss == pytest.approx(250.0 / 3.0)
    assert boundary_pnl == -50.0
    assert tail_mean_pnl == pytest.approx(-250.0 / 3.0)
    assert tail_mass == pytest.approx(1.5)
    assert es_loss >= var_loss


@pytest.mark.parametrize("confidence", [0.95, 0.99])
def test_approved_confidence_levels_use_nearest_rank(confidence: float):
    observations = [float(index - 391) for index in range(782)]
    losses = sorted(-value for value in observations)
    rank = math.ceil(confidence * len(observations))

    var_loss, es_loss, boundary_pnl, _, tail_mass = calculate_var_es(
        observations,
        confidence,
    )

    assert var_loss == losses[rank - 1]
    assert tail_mass == pytest.approx((1.0 - confidence) * 782)
    assert boundary_pnl == -var_loss
    assert es_loss >= var_loss


def test_var_and_es_are_monotonic_with_confidence():
    observations = [float(index - 391) for index in range(782)]
    var_95, es_95, *_ = calculate_var_es(observations, 0.95)
    var_99, es_99, *_ = calculate_var_es(observations, 0.99)

    assert var_99 >= var_95
    assert es_99 >= es_95


@pytest.mark.parametrize(
    ("observations", "confidence", "message"),
    [
        ([], 0.95, "at least one"),
        ([1.0, float("inf")], 0.95, "finite"),
        ([1.0], 1.0, "strictly between"),
    ],
)
def test_rejects_invalid_historical_risk_inputs(observations, confidence, message):
    with pytest.raises(ValueError, match=message):
        calculate_var_es(observations, confidence)
