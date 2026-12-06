"""Technical policy and governed artifact validation for Stage 5I."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
from pathlib import Path
import tomllib
from typing import Any


METRICS = {
    "ABS_NET_MWH": ("PHYSICAL_POSITION", "STAGE5A"),
    "GROSS_MWH": ("PHYSICAL_POSITION", "STAGE5A"),
    "ABS_NET_MTM": ("VALUATION_EXPOSURE", "STAGE5A"),
    "GROSS_ABS_MTM": ("VALUATION_EXPOSURE", "STAGE5A"),
    "MTM_CONCENTRATION": ("VALUATION_EXPOSURE", "STAGE5A"),
    "HISTORICAL_VAR": ("HISTORICAL_RISK", "HISTORICAL"),
    "HISTORICAL_ES": ("HISTORICAL_RISK", "HISTORICAL"),
    "PARAMETRIC_VAR": ("PARAMETRIC_RISK", "PARAMETRIC"),
    "PARAMETRIC_ES": ("PARAMETRIC_RISK", "PARAMETRIC"),
    "MONTE_CARLO_VAR": ("MONTE_CARLO_RISK", "MONTE_CARLO"),
    "MONTE_CARLO_ES": ("MONTE_CARLO_RISK", "MONTE_CARLO"),
    "STRESS_LOSS": ("STRESS_RESULT", "STRESS"),
}
LEVELS = frozenset(("PORTFOLIO", "BOOK", "COMMODITY", "MARKET", "DIRECTION", "CONTRACT_STATUS"))
SELECTOR_FIELDS = frozenset((
    "portfolio_id", "aggregation_level", "aggregation_key", "metric",
    "source_method", "unit", "currency", "confidence_bps", "scenario_id",
    "stress_catalog_version", "stress_catalog_fingerprint",
))
APPROVAL_FIELDS = frozenset(("owner", "approver", "approved_at", "approval_reference"))
DEFINITION_FIELDS = frozenset((
    "limit_id", "version", "obligation_id", "selector", "limit_amount",
    "warning_fraction", "critical_fraction", "effective_date", "expiry_date",
    "status", *APPROVAL_FIELDS,
))


@dataclass(frozen=True)
class Stage5IConfig:
    configuration_version: str
    configuration_snapshot: str
    configuration_hash: str
    absolute_tolerance: float
    relative_tolerance: float


@dataclass(frozen=True)
class GovernedArtifact:
    document: dict[str, Any]
    snapshot: str
    fingerprint: str


def load_stage5i_config(path: str | Path) -> Stage5IConfig:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    expected = {
        "stage": "5I",
        "configuration_version": "stage5i-1.0",
        "absolute_tolerance": 1e-9,
        "relative_tolerance": 1e-10,
    }
    if data != expected:
        raise ValueError("Stage 5I configuration differs from the approved technical policy")
    snapshot = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return Stage5IConfig(
        "stage5i-1.0", snapshot, hashlib.sha256(snapshot.encode()).hexdigest(),
        1e-9, 1e-10,
    )


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _fields(value: object, fields: frozenset[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError(f"{label} must contain exactly {sorted(fields)}")
    return value


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{label} must be a non-empty trimmed string")
    return value


def _version(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label} must be a positive integer")
    return value


def _date(value: object, label: str) -> date:
    text = _text(value, label)
    try:
        parsed = date.fromisoformat(text)
    except ValueError as error:
        raise ValueError(f"{label} must be an ISO date") from error
    if parsed.isoformat() != text:
        raise ValueError(f"{label} must be an ISO date")
    return parsed


def utc_timestamp(value: object, label: str) -> datetime:
    text = _text(value, label)
    if not text.endswith("Z"):
        raise ValueError(f"{label} must be a UTC timestamp ending in Z")
    try:
        parsed = datetime.fromisoformat(text[:-1] + "+00:00")
    except ValueError as error:
        raise ValueError(f"{label} must be an ISO UTC timestamp") from error
    if parsed.tzinfo != timezone.utc or "T" not in text:
        raise ValueError(f"{label} must be an ISO UTC timestamp")
    return parsed


def _decimal(value: object, label: str) -> str:
    text = _text(value, label)
    if "e" in text.lower() or text.startswith("+"):
        raise ValueError(f"{label} must be a non-exponent decimal string")
    try:
        number = Decimal(text)
    except InvalidOperation as error:
        raise ValueError(f"{label} must be a decimal string") from error
    if not number.is_finite():
        raise ValueError(f"{label} must be finite")
    normalized = format(number, "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    if number == 0:
        normalized = "0"
    if text != normalized:
        raise ValueError(f"{label} must be a canonical decimal string")
    return normalized


def _approval(value: object) -> dict[str, Any]:
    row = _fields(value, APPROVAL_FIELDS, "approval")
    for field in ("owner", "approver", "approval_reference"):
        _text(row[field], field)
    utc_timestamp(row["approved_at"], "approved_at")
    return row


def validate_selector(value: object) -> dict[str, Any]:
    row = _fields(value, SELECTOR_FIELDS, "selector")
    for field in ("portfolio_id", "aggregation_level", "aggregation_key", "metric", "source_method", "unit"):
        _text(row[field], field)
    if row["aggregation_level"] not in LEVELS or row["metric"] not in METRICS:
        raise ValueError("Unknown aggregation level or metric")
    metric = row["metric"]
    if row["source_method"] != METRICS[metric][1]:
        raise ValueError("Metric and source method do not match")
    if metric in ("ABS_NET_MWH", "GROSS_MWH"):
        if row["unit"] != "MWh" or row["currency"] is not None:
            raise ValueError("Position metrics require MWh and no currency")
    elif metric == "MTM_CONCENTRATION":
        if row["unit"] != "FRACTION" or row["currency"] not in ("EUR", "CHF"):
            raise ValueError("Concentration requires FRACTION and a valuation currency")
        if row["aggregation_level"] == "PORTFOLIO":
            raise ValueError("Concentration requires a non-portfolio group")
    elif row["currency"] not in ("EUR", "CHF") or row["unit"] != row["currency"]:
        raise ValueError("Monetary metrics require matching EUR or CHF unit and currency")
    is_risk = METRICS[metric][0] in ("HISTORICAL_RISK", "PARAMETRIC_RISK", "MONTE_CARLO_RISK")
    if is_risk:
        if (isinstance(row["confidence_bps"], bool) or not isinstance(row["confidence_bps"], int)
                or row["confidence_bps"] not in (9500, 9900)):
            raise ValueError("Risk metrics require confidence 9500 or 9900 basis points")
    elif row["confidence_bps"] is not None:
        raise ValueError("Confidence is only applicable to risk metrics")
    stress_fields = ("scenario_id", "stress_catalog_version", "stress_catalog_fingerprint")
    if metric == "STRESS_LOSS":
        for field in stress_fields:
            _text(row[field], field)
        digest = row["stress_catalog_fingerprint"]
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("Stress catalog fingerprint must be lowercase SHA-256")
    elif any(row[field] is not None for field in stress_fields):
        raise ValueError("Scenario selectors are only applicable to stress loss")
    return row


def _canonical(document: dict[str, Any]) -> GovernedArtifact:
    snapshot = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return GovernedArtifact(document, snapshot, hashlib.sha256(snapshot.encode("utf-8")).hexdigest())


def load_governed_artifact(path: str | Path, kind: str) -> GovernedArtifact:
    data = json.loads(
        Path(path).read_text(encoding="utf-8"), object_pairs_hook=_object,
        parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"Invalid JSON number {value}")),
    )
    if kind == "manifest":
        row = _fields(data, frozenset(("schema_version", "manifest_id", "version", "approval", "obligations")), kind)
        if row["schema_version"] != "stage5i-obligations-1.0":
            raise ValueError("Unsupported obligation schema version")
        _text(row["manifest_id"], "manifest_id")
        _version(row["version"], "manifest version")
        _approval(row["approval"])
        obligations = row["obligations"]
        if not isinstance(obligations, list) or not obligations:
            raise ValueError("At least one obligation is required")
        seen_ids: set[str] = set()
        seen_selectors: set[str] = set()
        for item in obligations:
            item = _fields(item, frozenset(("obligation_id", "selector")), "obligation")
            identifier = _text(item["obligation_id"], "obligation_id")
            selector = validate_selector(item["selector"])
            key = json.dumps(selector, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            if identifier in seen_ids or key in seen_selectors:
                raise ValueError("Duplicate obligation ID or selector")
            seen_ids.add(identifier)
            seen_selectors.add(key)
        row["obligations"] = sorted(obligations, key=lambda item: item["obligation_id"])
    elif kind == "catalogue":
        row = _fields(data, frozenset(("schema_version", "catalogue_id", "version", "definitions")), kind)
        if row["schema_version"] != "stage5i-catalogue-1.0":
            raise ValueError("Unsupported catalogue schema version")
        _text(row["catalogue_id"], "catalogue_id")
        _version(row["version"], "catalogue version")
        definitions = row["definitions"]
        if not isinstance(definitions, list):
            raise ValueError("Catalogue definitions must be a list")
        seen: set[tuple[str, int]] = set()
        for item in definitions:
            item = _fields(item, DEFINITION_FIELDS, "definition")
            key = (_text(item["limit_id"], "limit_id"), _version(item["version"], "definition version"))
            if key in seen:
                raise ValueError("Duplicate limit ID and version")
            seen.add(key)
            _text(item["obligation_id"], "obligation_id")
            selector = validate_selector(item["selector"])
            limit = Decimal(_decimal(item["limit_amount"], "limit_amount"))
            warning = Decimal(_decimal(item["warning_fraction"], "warning_fraction"))
            critical = Decimal(_decimal(item["critical_fraction"], "critical_fraction"))
            if limit <= 0 or not 0 < warning < 1 or critical <= 1:
                raise ValueError("Invalid limit or warning/critical fractions")
            if (not all(math.isfinite(float(value)) for value in (limit, warning, critical))
                    or float(limit) <= 0 or not 0 < float(warning) < 1 or float(critical) <= 1):
                raise ValueError("Limit and threshold values must be representable by SQLite REAL constraints")
            if selector["metric"] == "MTM_CONCENTRATION" and limit > 1:
                raise ValueError("Concentration limit must not exceed one")
            if _date(item["effective_date"], "effective_date") > _date(item["expiry_date"], "expiry_date"):
                raise ValueError("Definition expiry precedes effective date")
            if item["status"] not in ("ACTIVE", "INACTIVE"):
                raise ValueError("Invalid definition status")
            _approval({field: item[field] for field in APPROVAL_FIELDS})
        row["definitions"] = sorted(definitions, key=lambda item: (item["limit_id"], item["version"]))
    else:
        raise ValueError("Unknown governed artifact kind")
    return _canonical(row)
