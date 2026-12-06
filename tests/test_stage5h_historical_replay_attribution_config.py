from pathlib import Path

import pytest

from commodity_analytics.stage5h_historical_replay_attribution_config import (
    load_stage5h_config,
)
from test_stage5d_config import CONFIGS

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "stage5h_historical_replay_attribution.toml"


def test_stage5h_configuration_matches_historical_replay_policy():
    config = load_stage5h_config(CONFIG, *CONFIGS)
    assert config.configuration_version == "stage5h-1.0"
    assert config.method == "HISTORICAL_REPLAY_FACTOR_ATTRIBUTION"
    assert len(config.configuration_hash) == 64
    assert config.absolute_tolerance == 1e-9
    assert config.relative_tolerance == 1e-10


def test_stage5h_rejects_unapproved_attribution_method(tmp_path):
    altered = tmp_path / "stage5h.toml"
    altered.write_text(
        CONFIG.read_text(encoding="utf-8").replace(
            "HISTORICAL_REPLAY_FACTOR_ATTRIBUTION", "REALIZED_ATTRIBUTION",
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="approved historical replay policy"):
        load_stage5h_config(altered, *CONFIGS)
