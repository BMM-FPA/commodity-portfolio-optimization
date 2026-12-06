from pathlib import Path

import pytest

from commodity_analytics.stage5d_config import load_stage5d_config

ROOT = Path(__file__).resolve().parents[1]
CONFIGS = [ROOT / "config" / name for name in (
    "stage5d.toml", "stage5c.toml", "stage5b.toml", "stage5.toml",
    "stage4_2.toml", "stage4.toml", "stage3.toml", "stage2a.toml", "seeds.toml",
)]


def test_stage5d_configuration_matches_approved_policy():
    config = load_stage5d_config(*CONFIGS)
    assert config.stage5c.expected_scenarios == 782
    assert config.stage5c.expected_aggregation_groups == 18
    assert len(config.configuration_hash) == 64


def test_stage5d_rejects_unapproved_covariance(tmp_path):
    altered = tmp_path / "stage5d.toml"
    altered.write_text(CONFIGS[0].read_text().replace("CENTERED_SAMPLE_N_MINUS_ONE", "SHRUNK"))
    with pytest.raises(ValueError, match="approved methodology"):
        load_stage5d_config(altered, *CONFIGS[1:])
