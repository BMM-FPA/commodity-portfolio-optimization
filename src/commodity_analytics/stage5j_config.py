"""Stage 5J technical policy and governed synthetic hedge artefacts."""

from dataclasses import dataclass
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import tomllib
from typing import Any

from commodity_analytics.stage5i_config import (
    GovernedArtifact, _approval, _date, _decimal, _fields, _object, _text, _version,
)

CONFIG = {
    "stage": "5J",
    "configuration_version": "stage5j-1.0",
    "solver_package_version": "1.10.0",
    "absolute_tolerance": 1e-7,
    "relative_tolerance": 1e-9,
    "objective_absolute_tolerance": 1e-6,
    "objective_relative_tolerance": 1e-9,
    "time_limit_seconds": 300.0,
}

OPTIONS = {
    "solver": "simplex", "simplex_strategy": 1, "presolve": "on", "parallel": "off",
    "threads": 1, "random_seed": 0, "primal_feasibility_tolerance": 1e-7,
    "dual_feasibility_tolerance": 1e-7, "time_limit": 300.0,
    "output_flag": False, "log_to_console": False,
}


@dataclass(frozen=True)
class Stage5JConfig:
    configuration_snapshot: str
    configuration_hash: str


def load_stage5j_config(path: str | Path) -> Stage5JConfig:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    if data != CONFIG:
        raise ValueError("Stage 5J configuration differs from the approved technical policy")
    snapshot = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return Stage5JConfig(snapshot, hashlib.sha256(snapshot.encode()).hexdigest())


def _number(value: object, label: str, *, nonnegative: bool = False) -> Decimal:
    result = Decimal(_decimal(value, label))
    if (not math.isfinite(float(result)) or (result != 0 and float(result) == 0)
            or abs(result) >= Decimal("1e15") or (nonnegative and result < 0)):
        raise ValueError(f"{label} must be a finite representable number")
    return result


UNIVERSE_FIELDS = frozenset((
    "schema_version", "universe_id", "version", "portfolio_id", "effective_date",
    "expiry_date", "approval", "instruments",
))
INSTRUMENT_FIELDS = frozenset((
    "instrument_id", "version", "status", "instrument_type", "hedge_type",
    "market_id", "commodity", "delivery_month", "execution_book_id",
    "quantity_unit", "price_currency", "price_unit", "pricing_method",
    "buy_cap_mwh", "sell_cap_mwh", "post_position_min_mwh",
    "post_position_max_mwh", "transaction_cost_eur_per_mwh",
))
MANDATE_FIELDS = frozenset((
    "schema_version", "mandate_id", "version", "portfolio_id", "valuation_date",
    "effective_date", "expiry_date", "approval", "aggregation_level", "aggregation_key",
    "hedge_type", "objective", "allow_measured_subset", "aggregate_trade_cap_mwh",
    "transaction_cost_budget_chf", "universe_id", "universe_version",
))


def load_hedge_artifact(path: str | Path, kind: str) -> GovernedArtifact:
    data = json.loads(
        Path(path).read_text(encoding="utf-8"), object_pairs_hook=_object,
        parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"Invalid JSON number {value}")),
    )
    fields = UNIVERSE_FIELDS if kind == "universe" else MANDATE_FIELDS if kind == "mandate" else None
    if fields is None:
        raise ValueError("Unknown hedge artifact")
    row: dict[str, Any] = _fields(data, fields, kind)
    expected_schema = "stage5j-universe-1.0" if kind == "universe" else "stage5j-mandate-1.0"
    if row["schema_version"] != expected_schema:
        raise ValueError("Unsupported Stage 5J artifact schema")
    _text(row[f"{kind}_id"], f"{kind}_id")
    _version(row["version"], "version")
    _text(row["portfolio_id"], "portfolio_id")
    _approval(row["approval"])
    if _date(row["effective_date"], "effective_date") > _date(row["expiry_date"], "expiry_date"):
        raise ValueError("Artifact expiry precedes effective date")
    if kind == "universe":
        if not isinstance(row["instruments"], list) or not row["instruments"]:
            raise ValueError("Synthetic universe must contain instruments")
        ids: set[str] = set()
        active: set[tuple[str, str]] = set()
        for item in row["instruments"]:
            instrument = _fields(item, INSTRUMENT_FIELDS, "instrument")
            identifier = _text(instrument["instrument_id"], "instrument_id")
            if identifier in ids:
                raise ValueError("Duplicate instrument ID")
            ids.add(identifier)
            _version(instrument["version"], "instrument version")
            for name in ("market_id", "execution_book_id"):
                _text(instrument[name], name)
            month = _date(instrument["delivery_month"], "delivery_month")
            if month.day != 1:
                raise ValueError("Delivery month must be the first day of a month")
            constants = {
                "instrument_type": "SYNTHETIC_MONTHLY_FIXED_FORWARD", "hedge_type": "DIRECT",
                "quantity_unit": "MWh", "price_currency": "EUR", "price_unit": "EUR/MWh",
                "pricing_method": "VALUATION_DATE_FORWARD_AT_PAR",
            }
            if any(instrument[name] != value for name, value in constants.items()):
                raise ValueError("Only direct synthetic EUR monthly forwards are permitted")
            if instrument["status"] not in ("ACTIVE", "INACTIVE") or instrument["commodity"] not in ("POWER", "GAS"):
                raise ValueError("Invalid instrument status or commodity")
            for name in ("buy_cap_mwh", "sell_cap_mwh", "transaction_cost_eur_per_mwh"):
                _number(instrument[name], name, nonnegative=True)
            lower = _number(instrument["post_position_min_mwh"], "post_position_min_mwh")
            upper = _number(instrument["post_position_max_mwh"], "post_position_max_mwh")
            if lower > upper:
                raise ValueError("Position minimum exceeds maximum")
            key = (instrument["market_id"], instrument["delivery_month"])
            if instrument["status"] == "ACTIVE":
                if key in active:
                    raise ValueError("Duplicate active market and delivery month")
                active.add(key)
        row["instruments"] = sorted(row["instruments"], key=lambda item: item["instrument_id"])
    else:
        _date(row["valuation_date"], "valuation_date")
        for name in ("aggregation_key", "universe_id"):
            _text(row[name], name)
        _version(row["universe_version"], "universe_version")
        if (row["aggregation_level"] != "PORTFOLIO" or row["aggregation_key"] != row["portfolio_id"]
                or row["hedge_type"] != "DIRECT" or row["objective"] != "HISTORICAL_ES_99_CHF"
                or not isinstance(row["allow_measured_subset"], bool)):
            raise ValueError("Invalid portfolio, direct-hedge objective or coverage policy")
        _number(row["aggregate_trade_cap_mwh"], "aggregate_trade_cap_mwh", nonnegative=True)
        if row["transaction_cost_budget_chf"] is not None:
            _number(row["transaction_cost_budget_chf"], "transaction_cost_budget_chf", nonnegative=True)
    snapshot = json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return GovernedArtifact(row, snapshot, hashlib.sha256(snapshot.encode()).hexdigest())
