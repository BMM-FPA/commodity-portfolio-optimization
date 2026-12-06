from pathlib import Path

import pytest

from commodity_analytics.stage5g_config import load_stage5g_config
from commodity_analytics.stress_scenario_analysis import _resolve_shocks
from test_stage5d_config import CONFIGS


ROOT = Path(__file__).resolve().parents[1]
STAGE5G_CONFIG = ROOT / "config" / "stage5g.toml"


def _factor_panel():
    factors = [
        {
            "factor_id": f"{market}:{rank}",
            "factor_ordinal": (market_index * 24) + rank,
            "market_id": market,
            "curve_rank": rank,
        }
        for market_index, market in enumerate(("APN", "APS", "HGG", "AGH"))
        for rank in range(1, 25)
    ]
    factors.append({
        "factor_id": "EUR_CHF", "factor_ordinal": 97,
        "market_id": None, "curve_rank": None,
    })
    curves = {
        (market, rank): {
            "delivery_month": f"2026-{((rank - 1) % 12) + 1:02d}-01",
        }
        for market in ("APN", "APS", "HGG", "AGH")
        for rank in range(1, 25)
    }
    return factors, curves


def test_resolved_scenarios_preserve_factor_order_and_shock_shapes():
    config = load_stage5g_config(STAGE5G_CONFIG, *CONFIGS)
    factors, curves = _factor_panel()
    shocks = _resolve_shocks(config.scenarios, factors, curves)

    assert len(shocks) == 8
    assert all(len(vector) == 97 for vector in shocks.values())
    assert shocks["PARALLEL_COMMODITY_UP_20"] == (0.2,) * 96 + (0.0,)
    assert shocks["POWER_DOWN_GAS_UP"][:24] == (-0.15,) * 24
    assert shocks["POWER_DOWN_GAS_UP"][48:72] == (0.25,) * 24
    assert shocks["FRONT_END_RALLY"][:13] == (0.3,) * 3 + (0.2,) * 3 + (0.1,) * 6 + (0.0,)
    assert shocks["WINTER_SEASONAL_PREMIUM"][0] == -0.05
    assert shocks["WINTER_SEASONAL_PREMIUM"][1] == 0.25
    assert shocks["WINTER_SEASONAL_PREMIUM"][9] == 0.1
    assert shocks["EUR_WEAKENS_CHF_STRENGTHENS_10"][-1] == -0.1
    assert shocks["COMBINED_ENERGY_DOWN_CHF_STRENGTH"] == (-0.2,) * 96 + (-0.1,)


def test_seasonal_shocks_follow_delivery_month_not_curve_rank():
    config = load_stage5g_config(STAGE5G_CONFIG, *CONFIGS)
    factors, curves = _factor_panel()
    curves[("APN", 1)]["delivery_month"] = "2026-11-01"
    curves[("APN", 2)]["delivery_month"] = "2026-06-01"
    shocks = _resolve_shocks(config.scenarios, factors, curves)
    seasonal = shocks["WINTER_SEASONAL_PREMIUM"]
    assert seasonal[0] == 0.25
    assert seasonal[1] == -0.05
