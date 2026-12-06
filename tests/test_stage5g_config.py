from pathlib import Path

import pytest

from commodity_analytics.stage5g_config import load_stage5g_config
from test_stage5d_config import CONFIGS


ROOT = Path(__file__).resolve().parents[1]
STAGE5G_CONFIG = ROOT / "config" / "stage5g.toml"


def test_stage5g_configuration_matches_versioned_catalog():
    config = load_stage5g_config(STAGE5G_CONFIG, *CONFIGS)
    assert config.configuration_version == "stage5g-1.0"
    assert config.catalog_version == "stage5g-synthetic-1.0"
    assert len(config.configuration_hash) == 64
    assert tuple(row.scenario_id for row in config.scenarios) == (
        "PARALLEL_COMMODITY_UP_20",
        "PARALLEL_COMMODITY_DOWN_20",
        "POWER_DOWN_GAS_UP",
        "MARKET_BASIS_SPLIT",
        "FRONT_END_RALLY",
        "WINTER_SEASONAL_PREMIUM",
        "EUR_WEAKENS_CHF_STRENGTHENS_10",
        "COMBINED_ENERGY_DOWN_CHF_STRENGTH",
    )


def test_stage5g_rejects_unapproved_scenario_severity(tmp_path):
    altered = tmp_path / "stage5g.toml"
    altered.write_text(
        STAGE5G_CONFIG.read_text(encoding="utf-8").replace("APN = 0.2", "APN = 0.21", 1),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="approved synthetic catalog"):
        load_stage5g_config(altered, *CONFIGS)
