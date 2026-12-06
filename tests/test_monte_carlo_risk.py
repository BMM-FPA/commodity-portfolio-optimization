import numpy as np
import pytest

from commodity_analytics.monte_carlo_risk import _empirical_metrics, factorize_covariance


def test_symmetric_root_handles_repeated_and_singular_psd_eigenvalues():
    covariance = np.zeros((97, 97))
    covariance[0, 0] = 1.0
    covariance[1, 1] = 1.0
    result = factorize_covariance(covariance)
    np.testing.assert_allclose(result.loadings, result.loadings.T, atol=1e-14)
    np.testing.assert_allclose(result.loadings @ result.loadings.T, result.adjusted_covariance, atol=1e-14)
    assert np.linalg.matrix_rank(result.loadings, tol=1e-10) == 2
    assert result.raw_eigenvalues[0] >= result.raw_eigenvalues[-1]


def test_nearly_repeated_eigenvalues_are_averaged_only_within_tolerance():
    covariance = np.zeros((97, 97))
    covariance[0, 0] = 1.0
    covariance[1, 1] = 1.0 + 5e-13
    result = factorize_covariance(covariance)
    assert result.cluster_ids[0] == result.cluster_ids[1]
    assert result.effective_eigenvalues[0] == result.effective_eigenvalues[1]
    assert result.maximum_adjustment <= result.tolerance


def test_materially_negative_eigenvalue_is_not_repaired():
    covariance = np.eye(97)
    covariance[-1, -1] = -1e-4
    with pytest.raises(ValueError, match="materially negative"):
        factorize_covariance(covariance)


def test_nearest_rank_var_and_exact_tail_mean():
    pnl = -np.arange(1, 21, dtype=np.float64)
    rank, tail_count, var, es, boundary, tail_mean = _empirical_metrics(pnl, 0.95)
    assert (rank, tail_count) == (19, 1)
    assert (var, es, boundary, tail_mean) == (19.0, 20.0, -19.0, -20.0)
