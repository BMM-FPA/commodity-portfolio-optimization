import pytest

from commodity_analytics.historical_replay_pnl_attribution import _close
from commodity_analytics.stage5h_historical_replay_attribution_config import (
    load_stage5h_config,
)
from test_stage5d_config import CONFIGS
from test_stage5h_historical_replay_attribution_integration import STAGE5H_CONFIG


def test_attribution_tolerance_is_absolute_plus_relative():
    config = load_stage5h_config(STAGE5H_CONFIG, *CONFIGS)
    assert _close(100.0, 100.0000000105, config)
    assert not _close(100.0, 100.0000000111, config)
    assert _close(0.0, 0.0000000009, config)
    assert not _close(0.0, 0.0000000011, config)
