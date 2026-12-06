"""Approved Stage 5H historical replay attribution configuration."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import tomllib

from commodity_analytics.stage5d_config import Stage5DConfig, load_stage5d_config

MARKETS = ("APN", "APS", "HGG", "AGH")


@dataclass(frozen=True)
class Stage5HConfig:
    stage5d: Stage5DConfig
    configuration_version: str
    method: str
    configuration_hash: str
    configuration_snapshot: str
    absolute_tolerance: float
    relative_tolerance: float


def _expected_document() -> dict[str, object]:
    return {
        "stage": "5H",
        "configuration_version": "stage5h-1.0",
        "method": "HISTORICAL_REPLAY_FACTOR_ATTRIBUTION",
        "absolute_tolerance": 1e-9,
        "relative_tolerance": 1e-10,
        "expected_scenarios": 782,
        "expected_groups": 18,
        "commodity_factor_count": 96,
        "factor_count": 97,
        "factor_order": list(MARKETS),
        "forward_ranks": 24,
        "currencies": ["EUR", "CHF"],
        "fx_quote_convention": "CHF_PER_EUR",
        "energy_unit": "MWh",
        "commodity_price_unit": "EUR/MWh",
    }


def load_stage5h_config(
    stage5h_path: str | Path, *stage5d_paths: str | Path,
) -> Stage5HConfig:
    data = tomllib.loads(Path(stage5h_path).read_text(encoding="utf-8"))
    if data != _expected_document():
        raise ValueError("Stage 5H configuration differs from the approved historical replay policy")
    snapshot = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    stage5d = load_stage5d_config(*stage5d_paths)
    if (
        stage5d.configuration_version != "stage5d-1.0"
        or stage5d.stage5b.markets != MARKETS
        or stage5d.stage5b.forward_ranks != 24
        or stage5d.stage5c.expected_scenarios != 782
        or stage5d.stage5c.expected_aggregation_groups != 18
        or stage5d.stage5b.fx_quote_convention != "CHF_PER_EUR"
        or stage5d.stage5b.energy_unit != "MWh"
        or stage5d.stage5b.commodity_price_unit != "EUR/MWh"
    ):
        raise ValueError("Stage 5H requires the approved Stage 5D historical replay factor contract")
    return Stage5HConfig(
        stage5d=stage5d,
        configuration_version="stage5h-1.0",
        method="HISTORICAL_REPLAY_FACTOR_ATTRIBUTION",
        configuration_hash=hashlib.sha256(snapshot.encode("utf-8")).hexdigest(),
        configuration_snapshot=snapshot,
        absolute_tolerance=1e-9,
        relative_tolerance=1e-10,
    )
