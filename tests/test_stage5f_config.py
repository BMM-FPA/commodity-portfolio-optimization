from dataclasses import replace
from pathlib import Path

import pytest

from commodity_analytics.stage5f_config import load_stage5f_config
from commodity_analytics.monte_carlo_risk import _validate_config
from test_stage5d_config import CONFIGS, ROOT
from test_stage5e_config import STAGE5E_CONFIG


STAGE5F_CONFIG = ROOT / "config" / "stage5f.toml"


def test_approved_simulation_policy_and_fingerprint():
    config = load_stage5f_config(STAGE5F_CONFIG, STAGE5E_CONFIG, *CONFIGS)
    assert config.simulation_count == 100000
    assert config.seed == 5052026
    assert len(config.configuration_hash) == 64
    _validate_config(config)
    with pytest.raises(ValueError, match="configuration"):
        _validate_config(replace(config, seed=7))


@pytest.mark.parametrize(
    "old,new",
    [
        ("simulation_count = 100000", "simulation_count = 1000"),
        ('random_number_generator = "NUMPY_PCG64"', 'random_number_generator = "OTHER"'),
        ("factorization_tolerance = 0.000000000001", "factorization_tolerance = 0.01"),
        ("batch_count = 10", "batch_count = 9"),
    ],
)
def test_rejects_unapproved_policy(tmp_path, old, new):
    altered = tmp_path / "stage5f.toml"
    altered.write_text(STAGE5F_CONFIG.read_text().replace(old, new), encoding="utf-8")
    with pytest.raises(ValueError, match="approved methodology"):
        load_stage5f_config(altered, STAGE5E_CONFIG, *CONFIGS)
