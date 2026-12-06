import copy
import json
from pathlib import Path

import pytest

from commodity_analytics.stage5j_config import load_hedge_artifact, load_stage5j_config

ROOT = Path(__file__).resolve().parents[1]


def universe():
    return {
        "schema_version": "stage5j-universe-1.0", "universe_id": "SYNTHETIC-TEST", "version": 1,
        "portfolio_id": "PORT-SYN-CHF-001", "effective_date": "2025-01-01", "expiry_date": "2025-12-31",
        "approval": {"owner": "test", "approver": "test", "approved_at": "2025-01-01T00:00:00Z",
                     "approval_reference": "synthetic fixture"},
        "instruments": [{
            "instrument_id": "TEST-APN", "version": 1, "status": "ACTIVE",
            "instrument_type": "SYNTHETIC_MONTHLY_FIXED_FORWARD", "hedge_type": "DIRECT",
            "market_id": "APN", "commodity": "POWER", "delivery_month": "2026-01-01",
            "execution_book_id": "BOOK-HEDGE", "quantity_unit": "MWh", "price_currency": "EUR",
            "price_unit": "EUR/MWh", "pricing_method": "VALUATION_DATE_FORWARD_AT_PAR",
            "buy_cap_mwh": "10", "sell_cap_mwh": "10", "post_position_min_mwh": "-100",
            "post_position_max_mwh": "100", "transaction_cost_eur_per_mwh": "0.1",
        }],
    }


def mandate():
    return {
        "schema_version": "stage5j-mandate-1.0", "mandate_id": "SYNTHETIC-TEST", "version": 1,
        "portfolio_id": "PORT-SYN-CHF-001", "valuation_date": "2025-12-31",
        "effective_date": "2025-01-01", "expiry_date": "2025-12-31",
        "approval": {"owner": "test", "approver": "test", "approved_at": "2025-01-01T00:00:00Z",
                     "approval_reference": "synthetic fixture"},
        "aggregation_level": "PORTFOLIO", "aggregation_key": "PORT-SYN-CHF-001",
        "hedge_type": "DIRECT", "objective": "HISTORICAL_ES_99_CHF", "allow_measured_subset": True,
        "aggregate_trade_cap_mwh": "10", "transaction_cost_budget_chf": None,
        "universe_id": "SYNTHETIC-TEST", "universe_version": 1,
    }


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_config_and_governed_artifacts(tmp_path):
    assert len(load_stage5j_config(ROOT / "config" / "stage5j.toml").configuration_hash) == 64
    assert len(load_hedge_artifact(write(tmp_path / "universe.json", universe()), "universe").fingerprint) == 64
    assert len(load_hedge_artifact(write(tmp_path / "mandate.json", mandate()), "mandate").fingerprint) == 64


@pytest.mark.parametrize("field,value", [
    ("hedge_type", "CROSS"), ("buy_cap_mwh", "-1"), ("transaction_cost_eur_per_mwh", "NaN"),
])
def test_rejects_ungoverned_instrument(tmp_path, field, value):
    data = copy.deepcopy(universe())
    data["instruments"][0][field] = value
    with pytest.raises(ValueError):
        load_hedge_artifact(write(tmp_path / "universe.json", data), "universe")
