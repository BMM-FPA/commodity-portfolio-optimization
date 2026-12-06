from dataclasses import replace

import pytest

from commodity_analytics.stage5e_config import load_stage5e_config
from commodity_analytics.volatility_forecast import _validate_config
from test_stage5d_config import CONFIGS, ROOT


STAGE5E_CONFIG = ROOT / "config" / "stage5e.toml"


def test_approved_policy_and_fingerprint():
    config = load_stage5e_config(STAGE5E_CONFIG, *CONFIGS)
    assert config.decay == 0.94
    assert len(config.configuration_hash) == 64
    _validate_config(config)
    with pytest.raises(ValueError, match="configuration"):
        _validate_config(replace(config, decay=0.95))


@pytest.mark.parametrize("value", ["0.0", "1.0", "0.95", "nan", "inf", "true", '"0.94"'])
def test_rejects_unapproved_decay(tmp_path, value):
    path = tmp_path / "stage5e.toml"
    path.write_text(STAGE5E_CONFIG.read_text().replace("lambda = 0.94", f"lambda = {value}"))
    with pytest.raises(ValueError, match="approved methodology"):
        load_stage5e_config(path, *CONFIGS)
