"""Approved deterministic Stage 5G stress-scenario catalog."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import tomllib

from commodity_analytics.stage5d_config import Stage5DConfig, load_stage5d_config

MARKETS = ("APN", "APS", "HGG", "AGH")

EXPECTED_SCENARIOS = (
    {
        "scenario_id": "PARALLEL_COMMODITY_UP_20",
        "description": "All commodity factors rise 20 percent; EUR_CHF unchanged.",
        "profile": "MARKET",
        "market_shocks": {"APN": 0.2, "APS": 0.2, "HGG": 0.2, "AGH": 0.2},
        "rank_buckets": [],
        "month_shocks": [],
        "fx_shock": 0.0,
    },
    {
        "scenario_id": "PARALLEL_COMMODITY_DOWN_20",
        "description": "All commodity factors fall 20 percent; EUR_CHF unchanged.",
        "profile": "MARKET",
        "market_shocks": {"APN": -0.2, "APS": -0.2, "HGG": -0.2, "AGH": -0.2},
        "rank_buckets": [],
        "month_shocks": [],
        "fx_shock": 0.0,
    },
    {
        "scenario_id": "POWER_DOWN_GAS_UP",
        "description": "APN and APS fall 15 percent; HGG and AGH rise 25 percent.",
        "profile": "MARKET",
        "market_shocks": {"APN": -0.15, "APS": -0.15, "HGG": 0.25, "AGH": 0.25},
        "rank_buckets": [],
        "month_shocks": [],
        "fx_shock": 0.0,
    },
    {
        "scenario_id": "MARKET_BASIS_SPLIT",
        "description": (
            "APN rises 15 percent, APS falls 15 percent, HGG rises 20 percent, "
            "AGH falls 20 percent."
        ),
        "profile": "MARKET",
        "market_shocks": {"APN": 0.15, "APS": -0.15, "HGG": 0.2, "AGH": -0.2},
        "rank_buckets": [],
        "month_shocks": [],
        "fx_shock": 0.0,
    },
    {
        "scenario_id": "FRONT_END_RALLY",
        "description": (
            "All markets: ranks 1-3 rise 30 percent, 4-6 rise 20 percent, "
            "7-12 rise 10 percent, later ranks unchanged."
        ),
        "profile": "RANK",
        "market_shocks": {},
        "rank_buckets": [[1, 3, 0.3], [4, 6, 0.2], [7, 12, 0.1], [13, 24, 0.0]],
        "month_shocks": [],
        "fx_shock": 0.0,
    },
    {
        "scenario_id": "WINTER_SEASONAL_PREMIUM",
        "description": (
            "All markets: November-March rise 25 percent, April and October "
            "rise 10 percent, May-September fall 5 percent."
        ),
        "profile": "SEASONAL",
        "market_shocks": {},
        "rank_buckets": [],
        "month_shocks": [
            [1, -0.05], [2, 0.25], [3, 0.25], [4, 0.25], [5, 0.25], [6, -0.05],
            [7, -0.05], [8, -0.05], [9, -0.05], [10, 0.1], [11, 0.25], [12, 0.25],
        ],
        "fx_shock": 0.0,
    },
    {
        "scenario_id": "EUR_WEAKENS_CHF_STRENGTHENS_10",
        "description": "EUR weakens 10 percent against CHF; commodity factors unchanged.",
        "profile": "MARKET",
        "market_shocks": {"APN": 0.0, "APS": 0.0, "HGG": 0.0, "AGH": 0.0},
        "rank_buckets": [],
        "month_shocks": [],
        "fx_shock": -0.1,
    },
    {
        "scenario_id": "COMBINED_ENERGY_DOWN_CHF_STRENGTH",
        "description": (
            "All commodity factors fall 20 percent and EUR weakens 10 percent against CHF."
        ),
        "profile": "MARKET",
        "market_shocks": {"APN": -0.2, "APS": -0.2, "HGG": -0.2, "AGH": -0.2},
        "rank_buckets": [],
        "month_shocks": [],
        "fx_shock": -0.1,
    },
)


@dataclass(frozen=True)
class StressScenarioDefinition:
    scenario_id: str
    description: str
    profile: str
    market_shocks: tuple[tuple[str, float], ...]
    rank_buckets: tuple[tuple[int, int, float], ...]
    month_shocks: tuple[tuple[int, float], ...]
    fx_shock: float


@dataclass(frozen=True)
class Stage5GConfig:
    stage5d: Stage5DConfig
    configuration_version: str
    catalog_version: str
    configuration_hash: str
    configuration_snapshot: str
    aggregation_absolute_tolerance: float
    aggregation_relative_tolerance: float
    scenarios: tuple[StressScenarioDefinition, ...]


def _expected_document() -> dict[str, object]:
    return {
        "stage": "5G",
        "configuration_version": "stage5g-1.0",
        "catalog_version": "stage5g-synthetic-1.0",
        "aggregation_absolute_tolerance": 1e-9,
        "aggregation_relative_tolerance": 1e-10,
        "scenarios": list(EXPECTED_SCENARIOS),
    }


def _to_definition(row: dict[str, object]) -> StressScenarioDefinition:
    return StressScenarioDefinition(
        scenario_id=str(row["scenario_id"]),
        description=str(row["description"]),
        profile=str(row["profile"]),
        market_shocks=tuple(sorted(
            (str(market), float(shock))
            for market, shock in dict(row["market_shocks"]).items()
        )),
        rank_buckets=tuple(
            (int(first), int(last), float(shock))
            for first, last, shock in row["rank_buckets"]
        ),
        month_shocks=tuple(
            (int(month), float(shock))
            for month, shock in row["month_shocks"]
        ),
        fx_shock=float(row["fx_shock"]),
    )


def load_stage5g_config(
    stage5g_path: str | Path, *stage5d_paths: str | Path,
) -> Stage5GConfig:
    data = tomllib.loads(Path(stage5g_path).read_text(encoding="utf-8"))
    if data != _expected_document():
        raise ValueError("Stage 5G configuration differs from the approved synthetic catalog")
    scenarios = tuple(_to_definition(row) for row in data["scenarios"])
    snapshot = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    stage5d = load_stage5d_config(*stage5d_paths)
    if (
        stage5d.configuration_version != "stage5d-1.0"
        or stage5d.stage5c.expected_aggregation_groups != 18
        or stage5d.stage5b.markets != MARKETS
        or stage5d.stage5b.forward_ranks != 24
    ):
        raise ValueError("Stage 5G requires the approved Stage 5D 97-factor input contract")
    return Stage5GConfig(
        stage5d=stage5d,
        configuration_version="stage5g-1.0",
        catalog_version="stage5g-synthetic-1.0",
        configuration_hash=hashlib.sha256(snapshot.encode("utf-8")).hexdigest(),
        configuration_snapshot=snapshot,
        aggregation_absolute_tolerance=1e-9,
        aggregation_relative_tolerance=1e-10,
        scenarios=scenarios,
    )
