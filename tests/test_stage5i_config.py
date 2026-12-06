import copy
import json
from pathlib import Path

import pytest

from commodity_analytics.stage5i_config import load_governed_artifact, load_stage5i_config


ROOT = Path(__file__).resolve().parents[1]


def selector(metric="GROSS_MWH"):
    return {
        "portfolio_id": "PORT-SYN-CHF-001",
        "aggregation_level": "PORTFOLIO",
        "aggregation_key": "PORT-SYN-CHF-001",
        "metric": metric,
        "source_method": "STAGE5A",
        "unit": "MWh",
        "currency": None,
        "confidence_bps": None,
        "scenario_id": None,
        "stress_catalog_version": None,
        "stress_catalog_fingerprint": None,
    }


def manifest():
    return {
        "schema_version": "stage5i-obligations-1.0",
        "manifest_id": "SYNTHETIC-TEST",
        "version": 1,
        "approval": {
            "owner": "test owner",
            "approver": "test approver",
            "approved_at": "2025-01-01T00:00:00Z",
            "approval_reference": "synthetic test",
        },
        "obligations": [{"obligation_id": "POSITION", "selector": selector()}],
    }


def catalogue():
    return {
        "schema_version": "stage5i-catalogue-1.0",
        "catalogue_id": "SYNTHETIC-TEST",
        "version": 1,
        "definitions": [{
            "limit_id": "POSITION-LIMIT",
            "version": 1,
            "obligation_id": "POSITION",
            "selector": selector(),
            "limit_amount": "100",
            "warning_fraction": "0.8",
            "critical_fraction": "1.2",
            "effective_date": "2025-01-01",
            "expiry_date": "2025-12-31",
            "status": "ACTIVE",
            "owner": "test owner",
            "approver": "test approver",
            "approved_at": "2025-01-01T00:00:00Z",
            "approval_reference": "synthetic test",
        }],
    }


def write_artifact(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def test_technical_config_and_canonical_artifacts(tmp_path):
    config = load_stage5i_config(ROOT / "config" / "stage5i.toml")
    assert len(config.configuration_hash) == 64
    data = manifest()
    data["obligations"].append({
        "obligation_id": "OTHER",
        "selector": {**selector(), "aggregation_level": "BOOK", "aggregation_key": "BOOK-X"},
    })
    first = load_governed_artifact(write_artifact(tmp_path / "one.json", data), "manifest")
    data["obligations"].reverse()
    second = load_governed_artifact(write_artifact(tmp_path / "two.json", data), "manifest")
    assert first.fingerprint == second.fingerprint
    assert len(load_governed_artifact(write_artifact(tmp_path / "limits.json", catalogue()), "catalogue").fingerprint) == 64


@pytest.mark.parametrize("field,value", [
    ("limit_amount", "0"),
    ("warning_fraction", "1"),
    ("critical_fraction", "1"),
    ("limit_amount", "01"),
    ("limit_amount", "NaN"),
])
def test_rejects_invalid_thresholds(tmp_path, field, value):
    data = catalogue()
    data["definitions"][0][field] = value
    with pytest.raises(ValueError):
        load_governed_artifact(write_artifact(tmp_path / "limits.json", data), "catalogue")


def test_rejects_incompatible_selector_and_duplicate_json_keys(tmp_path):
    data = copy.deepcopy(manifest())
    data["obligations"][0]["selector"]["currency"] = "CHF"
    with pytest.raises(ValueError, match="Position metrics"):
        load_governed_artifact(write_artifact(tmp_path / "manifest.json", data), "manifest")
    data = copy.deepcopy(manifest())
    data["obligations"][0]["selector"]["aggregation_level"] = []
    with pytest.raises(ValueError, match="aggregation_level"):
        load_governed_artifact(write_artifact(tmp_path / "manifest.json", data), "manifest")
    path = tmp_path / "duplicate.json"
    path.write_text('{"schema_version":"a","schema_version":"b"}', encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate JSON key"):
        load_governed_artifact(path, "manifest")
