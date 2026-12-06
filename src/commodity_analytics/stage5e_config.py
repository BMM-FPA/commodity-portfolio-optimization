"""Approved Stage 5E forecasting policy."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import tomllib

from commodity_analytics.stage5d_config import Stage5DConfig, load_stage5d_config


@dataclass(frozen=True)
class Stage5EConfig:
    stage5d: Stage5DConfig
    configuration_version: str
    configuration_hash: str
    configuration_snapshot: str
    decay: float
    weight_tolerance: float
    estimator_absolute_tolerance: float
    estimator_relative_tolerance: float
    matrix_tolerance: float


def load_stage5e_config(stage5e_path: str | Path, *stage5d_paths: str | Path) -> Stage5EConfig:
    data = tomllib.loads(Path(stage5e_path).read_text(encoding="utf-8"))
    expected = {
        "method": "ZERO_MEAN_NORMALIZED_EWMA",
        "lambda": 0.94,
        "forecast_horizon": 1,
        "forecast_horizon_unit": "BUSINESS_DAY",
        "weight_tolerance": 1e-12,
        "estimator_absolute_tolerance": 1e-14,
        "estimator_relative_tolerance": 1e-10,
        "matrix_tolerance": 1e-12,
    }
    policy = data.get("forecast_policy")
    if (
        set(data) != {"stage", "configuration_version", "forecast_policy"}
        or data.get("stage") != "5E"
        or data.get("configuration_version") != "stage5e-1.0"
        or not isinstance(policy, dict)
        or policy != expected
        or any(type(policy.get(key)) is not type(value) for key, value in expected.items())
    ):
        raise ValueError("Stage 5E configuration differs from the approved methodology")
    snapshot = json.dumps(data, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(snapshot.encode("utf-8")).hexdigest()
    stage5d = load_stage5d_config(*stage5d_paths)
    return Stage5EConfig(stage5d, "stage5e-1.0", digest, snapshot, 0.94, 1e-12, 1e-14, 1e-10, 1e-12)
