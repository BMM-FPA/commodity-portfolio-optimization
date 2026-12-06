from commodity_analytics.parametric_controls import DATASETS
from commodity_analytics.volatility_controls import CONTROL_NAMES, INPUT_DATASETS, PARAMETRIC_DATASETS


def test_provenance_datasets_are_distinct():
    assert len(DATASETS) == 26
    assert len(PARAMETRIC_DATASETS) == 10
    assert len(INPUT_DATASETS) == len(set(INPUT_DATASETS)) == 36
    assert len(CONTROL_NAMES) == len(set(CONTROL_NAMES)) == 14
