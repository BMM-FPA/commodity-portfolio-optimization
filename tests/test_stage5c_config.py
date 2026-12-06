from pathlib import Path

import pytest

from commodity_analytics.stage5c_config import load_stage5c_config


ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATHS = (
    ROOT / "config" / "stage5c.toml",
    ROOT / "config" / "stage5b.toml",
    ROOT / "config" / "stage5.toml",
    ROOT / "config" / "stage4_2.toml",
    ROOT / "config" / "stage4.toml",
    ROOT / "config" / "stage3.toml",
    ROOT / "config" / "stage2a.toml",
    ROOT / "config" / "seeds.toml",
)


def test_loads_stage5c_policy_consistent_with_stage5b():
    config = load_stage5c_config(*CONFIG_PATHS)

    assert config.stage == "5C"
    assert config.configuration_version == "stage5c-1.0"
    assert config.coverage_policy_version == "stage5c-coverage-1.0"
    assert config.expected_scenarios == 782
    assert config.expected_aggregation_groups == 18
    assert config.confidence_levels == (0.95, 0.99)
    assert config.currencies == ("EUR", "CHF")
    assert config.var_method == "EMPIRICAL_NEAREST_RANK"
    assert config.es_method == "EXACT_FRACTIONAL_TAIL_MEAN"


@pytest.mark.parametrize(
    ("before", "after", "message"),
    [
        ("confidence_levels = [0.95, 0.99]", "confidence_levels = [0.90, 0.99]", "confidence"),
        ('end_date = "2025-12-31"', 'end_date = "2025-12-30"', "historical_end_date"),
        ('var_method = "EMPIRICAL_NEAREST_RANK"', 'var_method = "LINEAR_INTERPOLATION"', "VaR method"),
        (
            'version = "stage5c-coverage-1.0"',
            'version = "stage5c-coverage-2.0"',
            "coverage policy",
        ),
    ],
)
def test_rejects_unapproved_or_misaligned_risk_policy(
    tmp_path: Path,
    before: str,
    after: str,
    message: str,
):
    source = CONFIG_PATHS[0].read_text(encoding="utf-8")
    altered = tmp_path / "stage5c.toml"
    altered.write_text(source.replace(before, after), encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        load_stage5c_config(
            altered,
            *CONFIG_PATHS[1:],
        )
