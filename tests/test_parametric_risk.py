import numpy as np
import pytest

from commodity_analytics.parametric_risk import calculate_parametric_var_es, sample_covariance


def test_centred_sample_covariance_and_normal_risk():
    means, covariance = sample_covariance(np.array([[0.0, 1.0], [2.0, 3.0], [4.0, 5.0]]))
    np.testing.assert_allclose(means, [2, 3])
    np.testing.assert_allclose(covariance, [[4, 4], [4, 4]])
    variance, sigma, var, es = calculate_parametric_var_es(np.array([1.0, 0.0]), covariance, 0.95)
    assert variance == 4.0
    assert sigma == 2.0
    assert var == pytest.approx(2 * 1.6448536269514722)
    assert es == pytest.approx(2 * 2.062712807507425)
    _, _, var99, es99 = calculate_parametric_var_es(np.array([1.0, 0.0]), covariance, 0.99)
    assert var99 == pytest.approx(2 * 2.3263478740408408)
    assert es99 == pytest.approx(2 * 2.665214220345807)


def test_negative_variance_and_invalid_observations_are_rejected():
    with pytest.raises(ValueError, match="negative"):
        calculate_parametric_var_es(np.array([1.0]), np.array([[-1.0]]), 0.99)
    with pytest.raises(ValueError, match="finite"):
        sample_covariance(np.array([[1.0], [np.nan]]))
    assert calculate_parametric_var_es(np.array([0.0]), np.array([[0.0]]), 0.99) == (0, 0, 0, 0)
