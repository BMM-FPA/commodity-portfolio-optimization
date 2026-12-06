import numpy as np
import pytest

from commodity_analytics.volatility_forecast import ewma_covariance


def test_ewma_finite_window_and_cross_factor_covariance():
    returns = np.array([[1.0, 2.0], [3.0, -1.0], [2.0, 4.0]])
    weights, covariance = ewma_covariance(returns, 0.5)
    expected_weights = np.array([1 / 7, 2 / 7, 4 / 7])
    expected = sum(w * np.outer(row, row) for w, row in zip(expected_weights, returns, strict=True))
    np.testing.assert_allclose(weights, expected_weights)
    np.testing.assert_allclose(covariance, expected)
    assert covariance[0, 1] != 0
    assert np.linalg.eigvalsh(covariance)[0] >= 0


def test_zero_and_singular_factors_are_valid():
    weights, covariance = ewma_covariance(np.array([[0.0, 1.0, 2.0], [0.0, 2.0, 4.0]]))
    assert weights.sum() == pytest.approx(1.0)
    assert covariance[0, 0] == 0
    assert np.linalg.matrix_rank(covariance) == 1


@pytest.mark.parametrize("returns,decay", [
    ([[1.0], [float("nan")]], 0.94), ([[1.0]], 0.0),
    ([[1.0]], 1.0), ([[1.0]], True), ([], 0.94),
])
def test_invalid_ewma_inputs_are_rejected(returns, decay):
    with pytest.raises(ValueError):
        ewma_covariance(np.asarray(returns), decay)
