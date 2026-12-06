"""Approved Stage 5D parametric risk configuration."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import tomllib

from commodity_analytics.stage5b_config import Stage5BConfig, load_stage5b_config
from commodity_analytics.stage5c_config import Stage5CConfig, load_stage5c_config


@dataclass(frozen=True)
class Stage5DConfig:
    stage5b: Stage5BConfig
    stage5c: Stage5CConfig
    configuration_version: str
    configuration_hash: str
    absolute_tolerance: float
    relative_tolerance: float
    matrix_tolerance: float


def load_stage5d_config(
    stage5d_path: str | Path,
    stage5c_path: str | Path,
    stage5b_path: str | Path,
    stage5a_path: str | Path,
    stage4_2_path: str | Path,
    stage4_1_path: str | Path,
    stage3_path: str | Path,
    stage2a_path: str | Path,
    seeds_path: str | Path,
) -> Stage5DConfig:
    paths = (
        stage5d_path, stage5c_path, stage5b_path, stage5a_path, stage4_2_path,
        stage4_1_path, stage3_path, stage2a_path, seeds_path,
    )
    documents = [tomllib.loads(Path(path).read_text(encoding="utf-8")) for path in paths]
    data = documents[0]
    if data.get("stage") != "5D" or data.get("configuration_version") != "stage5d-1.0":
        raise ValueError("Unsupported Stage 5D configuration")
    policy = data.get("risk_policy")
    expected = {
        "method": "DELTA_NORMAL",
        "covariance": "CENTERED_SAMPLE_N_MINUS_ONE",
        "expected_pnl": "ZERO",
        "loss_sign_convention": "LOSS_POSITIVE",
        "confidence_levels": [0.95, 0.99],
        "currencies": ["EUR", "CHF"],
        "absolute_tolerance": 1e-9,
        "relative_tolerance": 1e-10,
        "matrix_tolerance": 1e-12,
    }
    if policy != expected or data.get("coverage_policy") != {
        "version": "stage5c-coverage-1.0"
    }:
        raise ValueError("Stage 5D policy differs from the approved methodology")
    stage5c = load_stage5c_config(*paths[1:])
    stage5b = load_stage5b_config(*paths[2:])
    if (
        stage5c.expected_scenarios != 782
        or stage5c.expected_aggregation_groups != 18
        or stage5b.expected_business_dates != 783
        or len(stage5b.markets) * stage5b.forward_ranks != 96
    ):
        raise ValueError("Stage 5D requires 782 observations, 97 factors and 18 groups")
    digest = hashlib.sha256(
        json.dumps(documents, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    return Stage5DConfig(stage5b, stage5c, "stage5d-1.0", digest, 1e-9, 1e-10, 1e-12)
