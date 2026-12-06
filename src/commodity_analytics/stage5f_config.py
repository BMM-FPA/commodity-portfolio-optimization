"""Approved Stage 5F Monte Carlo simulation policy."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import tomllib

from commodity_analytics.stage5e_config import Stage5EConfig, load_stage5e_config


@dataclass(frozen=True)
class Stage5FConfig:
    stage5e: Stage5EConfig
    configuration_version: str
    configuration_hash: str
    configuration_snapshot: str
    simulation_count: int
    seed: int
    random_number_generator: str
    normal_transform: str
    factorization_method: str
    factorization_tolerance: float
    simulation_tile_size: int
    batch_count: int
    confidence_levels: tuple[float, float]
    currencies: tuple[str, str]
    aggregation_absolute_tolerance: float
    aggregation_relative_tolerance: float
    stability_95_relative_tolerance: float
    stability_99_relative_tolerance: float
    stability_standard_error_multiple: float
    eigenspace_sign_tolerance_multiplier: float


def load_stage5f_config(
    stage5f_path: str | Path, stage5e_path: str | Path, *stage5d_paths: str | Path,
) -> Stage5FConfig:
    data = tomllib.loads(Path(stage5f_path).read_text(encoding="utf-8"))
    expected = {
        "stage": "5F",
        "configuration_version": "stage5f-1.0",
        "simulation_policy": {
            "method": "ZERO_MEAN_MULTIVARIATE_NORMAL",
            "simulation_count": 100000,
            "seed": 5052026,
            "random_number_generator": "NUMPY_PCG64",
            "normal_transform": "NUMPY_GENERATOR_STANDARD_NORMAL",
            "factorization_method": "SYMMETRIC_EIGENVALUE_SQUARE_ROOT",
            "eigenvalue_order": "DESCENDING",
            "factorization_tolerance": 1e-12,
            "simulation_tile_size": 256,
            "batch_count": 10,
            "confidence_levels": [0.95, 0.99],
            "currencies": ["EUR", "CHF"],
            "loss_sign_convention": "LOSS_POSITIVE",
            "aggregation_absolute_tolerance": 1e-9,
            "aggregation_relative_tolerance": 1e-10,
            "stability_95_relative_tolerance": 0.05,
            "stability_99_relative_tolerance": 0.10,
            "stability_standard_error_multiple": 3.0,
            "eigenspace_sign_tolerance_multiplier": 64.0,
        },
    }
    policy = data.get("simulation_policy")
    if data != expected or not isinstance(policy, dict) or any(
        type(policy.get(key)) is not type(value)
        for key, value in expected["simulation_policy"].items()
    ):
        raise ValueError("Stage 5F configuration differs from the approved methodology")
    snapshot = json.dumps(data, sort_keys=True, separators=(",", ":"))
    stage5e = load_stage5e_config(stage5e_path, *stage5d_paths)
    if (
        stage5e.configuration_version != "stage5e-1.0"
        or stage5e.stage5d.stage5c.confidence_levels != (0.95, 0.99)
        or stage5e.stage5d.stage5c.currencies != ("EUR", "CHF")
        or stage5e.stage5d.stage5c.expected_aggregation_groups != 18
    ):
        raise ValueError("Stage 5F requires the approved Stage 5E input contract")
    digest = hashlib.sha256(snapshot.encode("utf-8")).hexdigest()
    return Stage5FConfig(
        stage5e=stage5e,
        configuration_version="stage5f-1.0",
        configuration_hash=digest,
        configuration_snapshot=snapshot,
        simulation_count=100000,
        seed=5052026,
        random_number_generator="NUMPY_PCG64",
        normal_transform="NUMPY_GENERATOR_STANDARD_NORMAL",
        factorization_method="SYMMETRIC_EIGENVALUE_SQUARE_ROOT",
        factorization_tolerance=1e-12,
        simulation_tile_size=256,
        batch_count=10,
        confidence_levels=(0.95, 0.99),
        currencies=("EUR", "CHF"),
        aggregation_absolute_tolerance=1e-9,
        aggregation_relative_tolerance=1e-10,
        stability_95_relative_tolerance=0.05,
        stability_99_relative_tolerance=0.10,
        stability_standard_error_multiple=3.0,
        eigenspace_sign_tolerance_multiplier=64.0,
    )
