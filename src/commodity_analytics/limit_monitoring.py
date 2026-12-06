"""Position and risk-limit monitoring using governed, coverage-aware inputs."""

from __future__ import annotations

from datetime import date
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from typing import Any

from commodity_analytics.limit_monitoring_controls import (
    ARTIFACTS, BASE_DATASETS, BLOCKING_CONTROLS, CONTROL_NAMES, HISTORICAL_DATASETS,
    INPUT_DATASETS, MONTE_CARLO_DATASETS, STRESS_DATASETS,
)
from commodity_analytics.limit_monitoring_models import LimitMonitoringRunSummary
from commodity_analytics.monte_carlo_controls import STAGE5E_DATASETS
from commodity_analytics.parametric_controls import DATASETS, fingerprint, source_rows
from commodity_analytics.risk_controls import _fingerprint as historical_input_fingerprint
from commodity_analytics.stage5i_config import (
    METRICS, GovernedArtifact, Stage5IConfig, load_governed_artifact, utc_timestamp,
)
from commodity_analytics.volatility_controls import PARAMETRIC_DATASETS


class _Failure(Exception):
    def __init__(self, control: str, message: str, issues: list[tuple[str | None, str | None, str, str]] | None = None):
        super().__init__(message)
        self.control = control
        self.issues = issues or []


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _row(connection: sqlite3.Connection, query: str, parameters: tuple[object, ...]) -> dict[str, Any] | None:
    cursor = connection.execute(query, parameters)
    row = cursor.fetchone()
    if row is None:
        return None
    names = [column[0] for column in cursor.description]
    return dict(zip(names, row, strict=True))


def _rows(connection: sqlite3.Connection, query: str, parameters: tuple[object, ...]) -> list[dict[str, Any]]:
    cursor = connection.execute(query, parameters)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor]


def _required(metrics: set[str]) -> dict[str, bool]:
    families = {METRICS[metric][0] for metric in metrics}
    mc = "MONTE_CARLO_RISK" in families
    stress = "STRESS_RESULT" in families
    parametric = "PARAMETRIC_RISK" in families or mc or stress
    return {
        "historical": "HISTORICAL_RISK" in families or parametric,
        "parametric": parametric,
        "monte_carlo": mc,
        "stress": stress,
        "historical_results": "HISTORICAL_RISK" in families,
    }


def _required_datasets(requirements: dict[str, bool]) -> set[str]:
    result = set(BASE_DATASETS) | set(ARTIFACTS)
    if requirements["historical"]:
        result.update(name for name in HISTORICAL_DATASETS if name != "historical_var_es")
    if requirements["historical_results"]:
        result.add("historical_var_es")
    if requirements["parametric"]:
        result.update(PARAMETRIC_DATASETS)
    if requirements["monte_carlo"]:
        result.update(STAGE5E_DATASETS)
        result.update(MONTE_CARLO_DATASETS)
    if requirements["stress"]:
        result.update(STRESS_DATASETS)
    return result


def _load_artifact(path: str | Path | None, kind: str) -> GovernedArtifact:
    if path is None:
        raise _Failure(
            "artifact_schema_integrity", f"{kind} artifact is missing",
            [(None, None, "MISSING_ARTIFACT", f"{kind} artifact path is missing")],
        )
    try:
        return load_governed_artifact(path, kind)
    except FileNotFoundError as error:
        raise _Failure(
            "artifact_schema_integrity", f"{kind} artifact is missing: {path}",
            [(None, None, "MISSING_ARTIFACT", f"{kind} artifact is missing: {path}")],
        ) from error
    except OSError as error:
        raise _Failure(
            "artifact_schema_integrity", f"Cannot read {kind} artifact: {error}",
            [(None, None, "ARTIFACT_READ_ERROR", f"Cannot read {kind} artifact: {error}")],
        ) from error
    except (ValueError, UnicodeError) as error:
        raise _Failure(
            "artifact_schema_integrity", f"Invalid {kind} artifact: {error}",
            [(None, None, "INVALID_ARTIFACT", f"Invalid {kind} artifact: {error}")],
        ) from error


def _select_definitions(
    manifest: GovernedArtifact, catalogue: GovernedArtifact, valuation_date: str, cutoff: datetime,
) -> dict[str, dict[str, Any]]:
    issues: list[tuple[str | None, str | None, str, str]] = []
    if utc_timestamp(manifest.document["approval"]["approved_at"], "approved_at") > cutoff:
        issues.append((None, None, "UNAPPROVED_MANIFEST", "Manifest approval is after the monitoring cutoff"))
    selected: dict[str, dict[str, Any]] = {}
    definitions = catalogue.document["definitions"]
    for obligation in manifest.document["obligations"]:
        identifier = obligation["obligation_id"]
        candidates = [row for row in definitions if row["obligation_id"] == identifier]
        matching = [row for row in candidates if row["selector"] == obligation["selector"]]
        effective = [row for row in matching if row["status"] == "ACTIVE"
                     and row["effective_date"] <= valuation_date <= row["expiry_date"]]
        approved = [row for row in effective if utc_timestamp(row["approved_at"], "approved_at") <= cutoff]
        if len(approved) == 1 and len(effective) == 1:
            selected[identifier] = approved[0]
            continue
        if len(effective) > 1:
            code = "CONFLICTING_DEFINITIONS"
        elif effective and not approved:
            code = "UNAPPROVED_DEFINITION"
        elif matching and all(row["status"] == "INACTIVE" for row in matching):
            code = "INACTIVE_DEFINITION"
        elif matching and all(row["expiry_date"] < valuation_date for row in matching):
            code = "EXPIRED_DEFINITION"
        elif matching:
            code = "NOT_EFFECTIVE_DEFINITION"
        elif candidates:
            code = "SELECTOR_MISMATCH"
        else:
            code = "MISSING_DEFINITION"
        issues.append((identifier, None, code, f"{identifier}: {code}"))
    if issues:
        raise _Failure("obligation_completeness", "Governed obligations are not fully satisfied", issues)
    return selected


def _source_lineage(
    connection: sqlite3.Connection, ids: dict[str, str | None], requirements: dict[str, bool],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    for name in ("historical", "parametric", "monte_carlo", "stress"):
        if bool(ids[name]) != requirements[name]:
            raise _Failure("lineage_consistency", f"{name} run ID must be supplied exactly when required")
    if bool(ids["volatility"]) != requirements["monte_carlo"]:
        raise _Failure("lineage_consistency", "volatility run ID must be supplied exactly when Monte Carlo is required")
    base = _row(connection, """
        SELECT v.*, e.coverage_status, e.is_reconciled, e.blocking_control_count,
               e.selected_contract_count, e.contract_exposure_count, m.run_status
        FROM valuation_runs v JOIN exposure_run_summary e ON e.run_id = v.run_id
        JOIN run_manifest m ON m.run_id = v.run_id WHERE v.run_id = ?
    """, (ids["stage5a"],))
    if (base is None or base["run_status"] != "SUCCESS" or base["is_reconciled"] != 1
            or base["coverage_status"] not in ("FULL", "PARTIAL")
            or base["blocking_control_count"] != 0 or base["reporting_currency"] != "CHF"):
        raise _Failure("source_eligibility", "Stage 5A source is missing, failed, or unreconciled")
    reconciliation = _row(connection, "SELECT is_reconciled FROM exposure_run_reconciliation WHERE run_id = ?", (ids["stage5a"],))
    if reconciliation is None or reconciliation["is_reconciled"] != 1:
        raise _Failure("source_eligibility", "Stage 5A reconciliation view failed")
    sources: dict[str, dict[str, Any]] = {}
    if requirements["historical"]:
        historical = _row(connection, "SELECT * FROM historical_risk_run_summary WHERE run_id = ?", (ids["historical"],))
        replay = _row(connection, "SELECT * FROM pnl_run_summary WHERE run_id = ?", (ids["historical"],))
        if (historical is None or replay is None or historical["run_id"] != ids["stage5a"]
                or historical["is_reconciled"] != 1 or historical["coverage_status"] not in ("FULL", "PARTIAL")
                or replay["is_reconciled"] != 1 or replay["coverage_status"] not in ("FULL", "PARTIAL")):
            raise _Failure("source_eligibility", "Historical-risk and replay lineage is missing or unreconciled")
        sources["historical"] = historical
        reconciliation = _row(connection, "SELECT is_reconciled FROM historical_risk_run_reconciliation WHERE run_id = ?", (ids["historical"],))
        if reconciliation is None or reconciliation["is_reconciled"] != 1:
            raise _Failure("source_eligibility", "Historical-risk reconciliation view failed")
    if requirements["parametric"]:
        parametric = _row(connection, "SELECT * FROM parametric_risk_run_summary WHERE parametric_run_id = ?", (ids["parametric"],))
        if (parametric is None or parametric["run_status"] != "SUCCESS" or parametric["is_reconciled"] != 1
                or any(parametric[name] != ids["stage5a"] for name in (
                    "valuation_run_id", "exposure_run_id", "replay_run_id", "historical_risk_run_id"
                )) or parametric["valuation_date"] != base["valuation_date"]):
            raise _Failure("source_eligibility", "Stage 5D lineage is missing, mismatched, or unreconciled")
        sources["parametric"] = parametric
        reconciliation = _row(connection, "SELECT is_reconciled FROM parametric_risk_run_reconciliation WHERE parametric_run_id = ?", (ids["parametric"],))
        if reconciliation is None or reconciliation["is_reconciled"] != 1:
            raise _Failure("source_eligibility", "Stage 5D reconciliation view failed")
    if requirements["monte_carlo"]:
        vol = _row(connection, "SELECT * FROM volatility_forecast_run_summary WHERE volatility_run_id = ?", (ids["volatility"],))
        mc = _row(connection, "SELECT * FROM monte_carlo_risk_run_summary WHERE monte_carlo_run_id = ?", (ids["monte_carlo"],))
        if (vol is None or mc is None or vol["run_status"] != "SUCCESS" or mc["run_status"] != "SUCCESS"
                or vol["is_reconciled"] != 1 or mc["is_reconciled"] != 1
                or vol["parametric_run_id"] != ids["parametric"] or mc["parametric_run_id"] != ids["parametric"]
                or mc["volatility_run_id"] != ids["volatility"] or mc["valuation_date"] != base["valuation_date"]
                or vol["forecast_as_of_date"] != base["valuation_date"]
                or any(row[name] != ids["stage5a"] for row in (vol, mc) for name in (
                    "valuation_run_id", "exposure_run_id", "replay_run_id", "historical_risk_run_id"
                ))):
            raise _Failure("source_eligibility", "Stage 5E/5F lineage is missing, mismatched, or unreconciled")
        sources["volatility"] = vol
        sources["monte_carlo"] = mc
        for view, column, source_id in (
            ("volatility_forecast_run_reconciliation", "volatility_run_id", ids["volatility"]),
            ("monte_carlo_risk_run_reconciliation", "monte_carlo_run_id", ids["monte_carlo"]),
        ):
            reconciliation = _row(connection, f"SELECT counts_reconcile FROM {view} WHERE {column} = ?", (source_id,))
            if reconciliation is None or reconciliation["counts_reconcile"] != 1:
                raise _Failure("source_eligibility", f"{view} failed")
    if requirements["stress"]:
        stress = _row(connection, "SELECT * FROM stress_scenario_run_summary WHERE stress_scenario_run_id = ?", (ids["stress"],))
        if (stress is None or stress["run_status"] != "SUCCESS" or stress["is_reconciled"] != 1
                or stress["parametric_run_id"] != ids["parametric"] or stress["valuation_date"] != base["valuation_date"]
                or any(stress[name] != ids["stage5a"] for name in (
                    "valuation_run_id", "exposure_run_id", "replay_run_id", "historical_risk_run_id"
                ))):
            raise _Failure("source_eligibility", "Stage 5G lineage is missing, mismatched, or unreconciled")
        sources["stress"] = stress
        reconciliation = _row(connection, "SELECT counts_reconcile FROM stress_scenario_run_reconciliation WHERE stress_scenario_run_id = ?", (ids["stress"],))
        if reconciliation is None or reconciliation["counts_reconcile"] != 1:
            raise _Failure("source_eligibility", "Stage 5G reconciliation view failed")
    return base, sources


def _table_hash(connection: sqlite3.Connection, table: str, column: str, value: str) -> tuple[int, str]:
    columns = connection.execute(f"PRAGMA table_info({table})").fetchall()
    primary = [row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]]
    if not primary:
        raise ValueError(f"Dataset {table} has no primary key")
    return fingerprint(iter(connection.execute(
        f"SELECT * FROM {table} WHERE {column} = ? ORDER BY {', '.join(primary)}", (value,),
    )))


def _capture(
    connection: sqlite3.Connection, ids: dict[str, str | None], base: dict[str, Any],
    sources: dict[str, dict[str, Any]], required: set[str],
) -> dict[str, tuple[int, str, str | None, str]]:
    start = sources["historical"]["historical_start_date"] if "historical" in sources else base["valuation_date"]
    end = base["valuation_date"]
    captured: dict[str, tuple[int, str, str | None, str]] = {}
    for name in INPUT_DATASETS:
        if name not in required or name in ARTIFACTS:
            continue
        if name in DATASETS:
            count, digest = fingerprint(source_rows(
                connection, name, str(ids["stage5a"]), start, end, str(base["portfolio_id"]),
            ))
            source_id = None if name in ("contracts", "calendar", "forward_curves", "fx_rates", "markets") else ids["stage5a"]
            scope = f"stage5a={ids['stage5a']};portfolio={base['portfolio_id']};window={start}..{end}"
        elif name == "contract_delivery_periods":
            count, digest = fingerprint(iter(connection.execute(
                """SELECT p.* FROM contract_delivery_periods p JOIN contracts c USING (contract_id)
                   WHERE c.portfolio_id = ? ORDER BY p.contract_id, p.delivery_month""",
                (base["portfolio_id"],),
            )))
            source_id, scope = None, f"portfolio={base['portfolio_id']}"
        else:
            if name == "historical_var_es":
                column, source_id = "run_id", ids["historical"]
            elif name in PARAMETRIC_DATASETS:
                column, source_id = "parametric_run_id", ids["parametric"]
            elif name in STAGE5E_DATASETS:
                column, source_id = "volatility_run_id", ids["volatility"]
            elif name in MONTE_CARLO_DATASETS:
                column, source_id = "monte_carlo_run_id", ids["monte_carlo"]
            else:
                column, source_id = "stress_scenario_run_id", ids["stress"]
            assert source_id is not None
            count, digest = _table_hash(connection, name, column, source_id)
            scope = f"{column}={source_id}"
        captured[name] = (count, digest, source_id, scope)
    return captured


def _check_upstream_provenance(
    connection: sqlite3.Connection, ids: dict[str, str | None],
    requirements: dict[str, bool], captured: dict[str, tuple[int, str, str | None, str]],
) -> None:
    if requirements["historical"]:
        summary = _rows(connection, "SELECT * FROM pnl_run_summary WHERE run_id = ?", (ids["historical"],))
        aggregations = _rows(connection, """
            SELECT run_id, scenario_index, aggregation_level, aggregation_key, commodity, contract_count,
                   valued_contract_count, excluded_contract_count, unsupported_contract_count,
                   blocked_contract_count, pnl_eur, pnl_chf
            FROM pnl_aggregations WHERE run_id = ?
            ORDER BY scenario_index, aggregation_level, aggregation_key
        """, (ids["historical"],))
        originals = _rows(connection, """
            SELECT dataset_name, record_count, content_fingerprint
            FROM historical_risk_inputs WHERE run_id = ?
        """, (ids["historical"],))
        by_name = {row["dataset_name"]: row for row in originals}
        for name, rows in (("STAGE5B_RUN_SUMMARY", summary), ("STAGE5B_SCENARIO_AGGREGATIONS", aggregations)):
            original = by_name.get(name)
            if (original is None or original["record_count"] != len(rows)
                    or original["content_fingerprint"] != historical_input_fingerprint(rows)):
                raise _Failure("input_provenance_integrity", f"Historical-risk input fingerprint differs for {name}")
    baselines: list[tuple[str, str, str | None, tuple[str, ...]]] = []
    if requirements["parametric"]:
        baselines.append(("parametric_risk_inputs", "parametric_run_id", ids["parametric"], DATASETS))
    if requirements["monte_carlo"]:
        baselines.append(("volatility_forecast_inputs", "volatility_run_id", ids["volatility"], (*DATASETS, *PARAMETRIC_DATASETS)))
        baselines.append(("monte_carlo_risk_inputs", "monte_carlo_run_id", ids["monte_carlo"], (*DATASETS, *PARAMETRIC_DATASETS, *STAGE5E_DATASETS)))
    if requirements["stress"]:
        baselines.append(("stress_scenario_inputs", "stress_scenario_run_id", ids["stress"], (*DATASETS, *PARAMETRIC_DATASETS)))
    for table, column, source_id, names in baselines:
        rows = _rows(connection, f"""
            SELECT dataset_name, presence_status, record_count, content_fingerprint
            FROM {table} WHERE {column} = ?
        """, (source_id,))
        by_name = {row["dataset_name"]: row for row in rows}
        for name in names:
            row = by_name.get(name)
            if (row is None or row["presence_status"] != "PRESENT"
                    or (row["record_count"], row["content_fingerprint"]) != captured[name][:2]):
                raise _Failure("input_provenance_integrity", f"{table} source fingerprint differs for {name}")


_GROUP_COLUMNS = {
    "PORTFOLIO": "portfolio_id", "BOOK": "book_id", "COMMODITY": "commodity",
    "MARKET": "market_id", "DIRECTION": "direction", "CONTRACT_STATUS": "contract_status",
}


def _close(left: float, right: float, config: Stage5IConfig) -> bool:
    return abs(left - right) <= config.absolute_tolerance + config.relative_tolerance * max(abs(left), abs(right))


def _contracts(connection: sqlite3.Connection, base: dict[str, Any], config: Stage5IConfig) -> list[dict[str, Any]]:
    rows = _rows(connection, """
        SELECT e.*, c.risk_inclusion_flag, c.delivery_start_month, c.delivery_end_month,
               v.outcome_status AS valuation_outcome, v.total_value_eur AS valuation_eur,
               v.total_value_chf AS valuation_chf
        FROM contract_exposures e JOIN contracts c USING (contract_id)
        JOIN valuation_contract_results v ON v.run_id = e.run_id AND v.contract_id = e.contract_id
        WHERE e.run_id = ? ORDER BY e.contract_id
    """, (base["run_id"],))
    if len(rows) != base["contract_exposure_count"] or len(rows) != base["selected_contract_count"]:
        raise _Failure("group_population_integrity", "Contract exposures do not match the Stage 5A summary")
    schedules = _rows(connection, """
        SELECT p.* FROM contract_delivery_periods p JOIN contracts c USING (contract_id)
        WHERE c.portfolio_id = ? ORDER BY p.contract_id, p.delivery_month
    """, (base["portfolio_id"],))
    periods: dict[str, list[dict[str, Any]]] = {}
    for row in schedules:
        periods.setdefault(row["contract_id"], []).append(row)
    deliveries = _rows(connection, """
        SELECT * FROM valuation_delivery_results WHERE run_id = ? ORDER BY contract_id, delivery_month
    """, (base["run_id"],))
    components: dict[str, list[dict[str, Any]]] = {}
    for row in deliveries:
        components.setdefault(row["contract_id"], []).append(row)
    for row in rows:
        if row["outcome_status"] != row["valuation_outcome"]:
            raise _Failure("group_population_integrity", f"Valuation outcome differs for {row['contract_id']}")
        quantity = 0.0
        planned_months: list[str] = []
        if row["contract_status"] == "OPEN":
            if row["delivery_status"] not in ("PRE_DELIVERY", "IN_DELIVERY"):
                raise _Failure("group_population_integrity", f"Invalid delivery status for {row['contract_id']}")
            schedule = periods.get(row["contract_id"], [])
            if not schedule:
                raise _Failure("group_population_integrity", f"Missing delivery schedule for {row['contract_id']}")
            try:
                first = date.fromisoformat(row["delivery_start_month"])
                last = date.fromisoformat(row["delivery_end_month"])
            except ValueError as error:
                raise _Failure("group_population_integrity", f"Invalid delivery dates for {row['contract_id']}") from error
            months = []
            current = first
            while current <= last:
                months.append(current.isoformat())
                current = date(current.year + (current.month == 12), current.month % 12 + 1, 1)
            if [item["delivery_month"] for item in schedule] != months:
                raise _Failure("group_population_integrity", f"Incomplete delivery schedule for {row['contract_id']}")
            for item in schedule:
                amount = item["quantity_mwh"]
                if not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount <= 0:
                    raise _Failure("numeric_finiteness", f"Invalid planned quantity for {row['contract_id']}")
                if item["period_status"] == "PLANNED":
                    if item["delivery_month"] <= base["valuation_date"]:
                        raise _Failure("group_population_integrity", f"Past planned delivery for {row['contract_id']}")
                    quantity += amount
                    planned_months.append(item["delivery_month"])
                elif item["period_status"] == "DELIVERED":
                    if item["delivery_month"] > base["valuation_date"]:
                        raise _Failure("group_population_integrity", f"Future delivered period for {row['contract_id']}")
                elif item["period_status"] != "CANCELLED":
                    raise _Failure("group_population_integrity", f"Invalid delivery period for {row['contract_id']}")
        expected_buy = quantity if row["direction"] == "BUY" else 0.0
        expected_sell = quantity if row["direction"] == "SELL" else 0.0
        if not (_close(row["buy_quantity_mwh"], expected_buy, config)
                and _close(row["sell_quantity_mwh"], expected_sell, config)
                and _close(row["net_mwh"], expected_buy - expected_sell, config)
                and _close(row["absolute_gross_mwh"], expected_buy + expected_sell, config)):
            raise _Failure("group_population_integrity", f"Quantity reconciliation failed for {row['contract_id']}")
        values = components.get(row["contract_id"], [])
        if row["outcome_status"] == "VALUED":
            if not values or [item["delivery_month"] for item in values] != planned_months:
                raise _Failure("group_population_integrity", f"Valued delivery periods do not reconcile for {row['contract_id']}")
            total_eur = total_chf = total_mwh = 0.0
            for item in values:
                if (item["valuation_date"] != base["valuation_date"] or item["fx_date"] != base["valuation_date"]
                        or item["market_id"] != row["market_id"]
                        or item["direction_sign"] != (1 if row["direction"] == "BUY" else -1)
                        or not all(isinstance(item[field], (int, float)) and math.isfinite(item[field])
                                   for field in ("quantity_mwh", "value_eur", "value_chf", "fx_rate_chf_per_eur"))
                        or item["quantity_mwh"] <= 0 or item["fx_rate_chf_per_eur"] <= 0
                        or not _close(item["value_chf"], item["value_eur"] * item["fx_rate_chf_per_eur"], config)):
                    raise _Failure("group_population_integrity", f"Invalid valuation component for {row['contract_id']}")
                total_mwh += item["quantity_mwh"]
                total_eur += item["value_eur"]
                total_chf += item["value_chf"]
            if (not _close(total_mwh, quantity, config)
                    or not _close(total_eur, row["valuation_eur"], config)
                    or not _close(total_chf, row["valuation_chf"], config)
                    or not _close(total_eur, row["net_value_eur"], config)
                    or not _close(total_chf, row["net_value_chf"], config)):
                raise _Failure("group_population_integrity", f"Valuation values do not reconcile for {row['contract_id']}")
        elif values:
            raise _Failure("group_population_integrity", f"Non-valued contract {row['contract_id']} has valuation components")
        if row["contract_status"] == "OPEN" and row["risk_inclusion_flag"] == 1 and row["outcome_status"] in ("EXCLUDED", "BLOCKED"):
            raise _Failure("coverage_and_nullability", f"Active contract {row['contract_id']} is excluded or blocked")
    return rows


def _coverage_for_contracts(
    members: list[dict[str, Any]], family: str,
) -> dict[str, Any]:
    active = [r for r in members if r["contract_status"] == "OPEN" and r["risk_inclusion_flag"] == 1]
    blocked = [r for r in active if r["outcome_status"] in ("EXCLUDED", "BLOCKED")]
    measured = active if family == "PHYSICAL_POSITION" else [r for r in active if r["outcome_status"] == "VALUED"]
    unmeasured = [] if family == "PHYSICAL_POSITION" else [r for r in active if r["outcome_status"] == "UNSUPPORTED"]
    if blocked:
        status = "BLOCKED"
    elif measured and unmeasured:
        status = "PARTIALLY_MEASURED"
    elif measured:
        status = "FULLY_MEASURED"
    elif unmeasured:
        status = "UNSUPPORTED_ACTIVE"
    elif members:
        status = "EXCLUDED_INACTIVE"
    else:
        status = "NO_ACTIVE_EXPOSURE"
    return {
        "coverage_status": status, "member_count": len(members), "applicable_count": len(active),
        "measured_count": len(measured), "unmeasured_count": len(unmeasured),
        "blocked_count": len(blocked), "excluded_count": len(members) - len(active),
        "out_of_scope_valued_count": 0, "source_coverage_json": None,
    }


def _risk_coverage(
    connection: sqlite3.Connection, ids: dict[str, str | None], family: str, level: str, key: str,
) -> dict[str, Any]:
    historical = _row(connection, """
        SELECT * FROM historical_risk_group_coverage
        WHERE run_id = ? AND aggregation_level = ? AND aggregation_key = ?
    """, (ids["historical"], level, key))
    if historical is None:
        raise _Failure("coverage_and_nullability", f"Missing Stage 5C.1 coverage for {level}/{key}")
    table, column, source_id = {
        "HISTORICAL_RISK": ("historical_risk_group_coverage", "run_id", ids["historical"]),
        "PARAMETRIC_RISK": ("parametric_risk_group_coverage", "parametric_run_id", ids["parametric"]),
        "MONTE_CARLO_RISK": ("monte_carlo_risk_group_coverage", "monte_carlo_run_id", ids["monte_carlo"]),
        "STRESS_RESULT": ("stress_scenario_group_coverage", "stress_scenario_run_id", ids["stress"]),
    }[family]
    upstream = _row(connection, f"""
        SELECT * FROM {table} WHERE {column} = ? AND aggregation_level = ? AND aggregation_key = ?
    """, (source_id, level, key))
    fields = (
        "coverage_status", "coverage_policy_version", "member_contract_count", "active_risk_bearing_count",
        "valued_active_count", "unsupported_active_count", "blocked_active_count",
        "excluded_inactive_count", "out_of_scope_valued_count",
    )
    if upstream is None or any(upstream[field] != historical[field] for field in fields):
        raise _Failure("coverage_and_nullability", f"{family} coverage differs from Stage 5C.1")
    if historical["coverage_status"] == "BLOCKED":
        raise _Failure("coverage_and_nullability", f"Blocked risk group {level}/{key}")
    return {
        "coverage_status": historical["coverage_status"],
        "member_count": historical["member_contract_count"],
        "applicable_count": historical["active_risk_bearing_count"],
        "measured_count": historical["valued_active_count"],
        "unmeasured_count": historical["unsupported_active_count"],
        "blocked_count": historical["blocked_active_count"],
        "excluded_count": historical["excluded_inactive_count"],
        "out_of_scope_valued_count": historical["out_of_scope_valued_count"],
        "source_coverage_json": _json({field: historical[field] for field in fields}),
    }


def _risk_amount(
    connection: sqlite3.Connection, ids: dict[str, str | None], selector: dict[str, Any],
    sources: dict[str, dict[str, Any]],
) -> tuple[float | None, float | None, float | None]:
    metric, level, key, currency = (selector[name] for name in ("metric", "aggregation_level", "aggregation_key", "currency"))
    if metric == "STRESS_LOSS":
        stress = sources["stress"]
        if (selector["stress_catalog_version"] != stress["catalog_version"]
                or selector["stress_catalog_fingerprint"] != stress["catalog_fingerprint"]):
            raise _Failure("metric_unit_compatibility", "Stress scenario catalogue does not match the selected run")
        row = _row(connection, """
            SELECT stressed_pnl, stress_loss FROM stress_scenario_pnl_results
            WHERE stress_scenario_run_id = ? AND scenario_id = ?
              AND aggregation_level = ? AND aggregation_key = ? AND currency = ?
        """, (ids["stress"], selector["scenario_id"], level, key, currency))
        if row is None:
            raise _Failure("metric_unit_compatibility", "Stress result key is missing")
        pnl, loss = row["stressed_pnl"], row["stress_loss"]
        if ((pnl is None) != (loss is None)
                or (pnl is not None and (not math.isfinite(pnl) or not math.isfinite(loss) or loss != -pnl))):
            raise _Failure("evaluation_reconciliation", "Stress P&L and signed loss do not reconcile")
        return (None if pnl is None else max(0.0, -pnl)), pnl, loss
    if metric.startswith("HISTORICAL_"):
        table, column, source_id = "historical_var_es_reporting", "run_id", ids["historical"]
    elif metric.startswith("PARAMETRIC_"):
        table, column, source_id = "parametric_var_es", "parametric_run_id", ids["parametric"]
    else:
        table, column, source_id = "monte_carlo_var_es", "monte_carlo_run_id", ids["monte_carlo"]
    amount_column = "value_at_risk_loss" if metric.endswith("_VAR") else "expected_shortfall_loss"
    row = _row(connection, f"""
        SELECT {amount_column} AS amount FROM {table}
        WHERE {column} = ? AND aggregation_level = ? AND aggregation_key = ?
          AND currency = ? AND confidence_level = ?
    """, (source_id, level, key, currency, selector["confidence_bps"] / 10000))
    if row is None:
        raise _Failure("metric_unit_compatibility", f"Missing {metric} source result")
    raw = row["amount"]
    if raw is not None and (not isinstance(raw, (int, float)) or not math.isfinite(raw)):
        raise _Failure("numeric_finiteness", f"Non-finite {metric} source result")
    return raw, None, None


def _threshold(value: float, definition: dict[str, Any]) -> tuple[float, str]:
    ratio = Fraction.from_float(value) / Fraction(Decimal(definition["limit_amount"]))
    warning = Fraction(Decimal(definition["warning_fraction"]))
    critical = Fraction(Decimal(definition["critical_fraction"]))
    band = ("BELOW_WARNING" if ratio < warning else "WARNING" if ratio < 1
            else "BREACH" if ratio < critical else "CRITICAL")
    try:
        utilisation = float(ratio)
    except OverflowError as error:
        raise _Failure("numeric_finiteness", "Utilisation overflows") from error
    if not math.isfinite(utilisation):
        raise _Failure("numeric_finiteness", "Utilisation is not finite")
    return utilisation, band


def _concentration(
    numerator: float, denominator: float, status: str, denominator_status: str, config: Stage5IConfig,
) -> tuple[str, float | None, bool]:
    if not math.isfinite(numerator) or not math.isfinite(denominator):
        raise _Failure("numeric_finiteness", "Concentration components must be finite")
    if "UNSUPPORTED_ACTIVE" in (status, denominator_status):
        return "UNSUPPORTED_ACTIVE", None, False
    if "PARTIALLY_MEASURED" in (status, denominator_status):
        return "PARTIALLY_MEASURED", None, False
    if denominator == 0:
        return status, None, True
    if numerator > denominator and not _close(numerator, denominator, config):
        raise _Failure("concentration_reconciliation", "Concentration numerator exceeds denominator")
    return status, numerator / denominator, False


def _calculate(
    connection: sqlite3.Connection, run_id: str, ids: dict[str, str | None],
    base: dict[str, Any], sources: dict[str, dict[str, Any]], manifest: GovernedArtifact,
    definitions: dict[str, dict[str, Any]], config: Stage5IConfig, stamp: str,
) -> tuple[int, int, int]:
    contracts = _contracts(connection, base, config)
    for level, column in _GROUP_COLUMNS.items():
        groups: dict[str, list[dict[str, Any]]] = {}
        for contract in contracts:
            groups.setdefault(str(contract[column]), []).append(contract)
        aggregates = _rows(connection, """
            SELECT * FROM exposure_aggregations WHERE run_id = ? AND aggregation_level = ?
        """, (ids["stage5a"], level))
        observed = {row["aggregation_key"]: row for row in aggregates}
        if set(observed) != set(groups):
            raise _Failure("group_population_integrity", f"{level} aggregation keys do not reconcile")
        for key, members in groups.items():
            aggregate = observed[key]
            for field in ("buy_quantity_mwh", "sell_quantity_mwh", "net_mwh", "absolute_gross_mwh"):
                total = sum(float(contract[field]) for contract in members)
                if not _close(total, float(aggregate[field]), config):
                    raise _Failure("group_population_integrity", f"{level}/{key} {field} does not reconcile")
            for field in ("net_value_eur", "net_value_chf"):
                values = [float(contract[field]) for contract in members if contract["outcome_status"] == "VALUED"]
                actual = aggregate[field]
                if (values and (actual is None or not _close(sum(values), float(actual), config))
                        or (not values and actual is not None)):
                    raise _Failure("group_population_integrity", f"{level}/{key} {field} does not reconcile")
    coverage_cache: dict[tuple[str, str, str], dict[str, Any]] = {}
    event_count = 0

    def coverage(family: str, level: str, key: str) -> dict[str, Any]:
        cache_key = (family, level, key)
        if cache_key in coverage_cache:
            return coverage_cache[cache_key]
        members = [r for r in contracts if str(r[_GROUP_COLUMNS[level]]) == key]
        if family in ("PHYSICAL_POSITION", "VALUATION_EXPOSURE"):
            group = _row(connection, """
                SELECT aggregation_key FROM exposure_aggregations
                WHERE run_id = ? AND aggregation_level = ? AND aggregation_key = ?
            """, (ids["stage5a"], level, key))
            if group is None:
                if level == "MARKET":
                    known = connection.execute("SELECT 1 FROM markets WHERE market_id = ?", (key,)).fetchone() is not None
                else:
                    known = key in {
                        "PORTFOLIO": (base["portfolio_id"],), "COMMODITY": ("POWER", "GAS"),
                        "DIRECTION": ("BUY", "SELL"),
                        "CONTRACT_STATUS": ("OPEN", "SETTLED", "EXPIRED", "TERMINATED"),
                    }.get(level, ())
                if members or not known:
                    raise _Failure("group_population_integrity", f"Unknown or unreconciled Stage 5A group {level}/{key}")
            result = _coverage_for_contracts(members, family)
        else:
            result = _risk_coverage(connection, ids, family, level, key)
            independent = _coverage_for_contracts(members, "VALUATION_EXPOSURE")
            for field in ("coverage_status", "member_count", "applicable_count", "measured_count",
                          "unmeasured_count", "blocked_count", "excluded_count"):
                if result[field] != independent[field]:
                    raise _Failure("group_population_integrity", f"Source {field} differs for {level}/{key}")
        if result["coverage_status"] == "BLOCKED":
            raise _Failure("coverage_and_nullability", f"Blocked {family} group {level}/{key}")
        connection.execute("""
            INSERT INTO limit_monitoring_group_coverage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            run_id, family, level, key, result["coverage_status"], result["member_count"],
            result["applicable_count"], result["measured_count"], result["unmeasured_count"],
            result["blocked_count"], result["excluded_count"], result["out_of_scope_valued_count"],
            result["source_coverage_json"],
        ))
        coverage_cache[cache_key] = result
        return result

    for obligation in manifest.document["obligations"]:
        identifier, selector = obligation["obligation_id"], obligation["selector"]
        if selector["portfolio_id"] != base["portfolio_id"]:
            raise _Failure("metric_unit_compatibility", f"Portfolio mismatch for {identifier}")
        if selector["aggregation_level"] == "PORTFOLIO" and selector["aggregation_key"] != base["portfolio_id"]:
            raise _Failure("metric_unit_compatibility", f"Portfolio group mismatch for {identifier}")
        definition = definitions[identifier]
        connection.execute("""
            INSERT INTO limit_monitoring_obligations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            run_id, identifier, _json(selector), selector["portfolio_id"], selector["aggregation_level"],
            selector["aggregation_key"], selector["metric"], selector["source_method"], selector["unit"],
            selector["currency"], selector["confidence_bps"], selector["scenario_id"],
            selector["stress_catalog_version"], selector["stress_catalog_fingerprint"],
        ))
        connection.execute("""
            INSERT INTO limit_monitoring_definitions VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            run_id, identifier, definition["limit_id"], definition["version"], _json(definition),
            definition["limit_amount"], definition["warning_fraction"], definition["critical_fraction"],
        ))
        metric = selector["metric"]
        family = METRICS[metric][0]
        level, key = selector["aggregation_level"], selector["aggregation_key"]
        group = coverage(family, level, key)
        status = group["coverage_status"]
        effective = status
        denominator_status = None
        measure: float | None = None
        source_value: float | None = None
        pnl: float | None = None
        signed_stress: float | None = None
        monitored_stress: float | None = None
        not_applicable = False
        members = [r for r in contracts if str(r[_GROUP_COLUMNS[level]]) == key]
        active = [r for r in members if r["contract_status"] == "OPEN" and r["risk_inclusion_flag"] == 1]
        valued = [r for r in active if r["outcome_status"] == "VALUED"]
        if family == "PHYSICAL_POSITION":
            measure = (abs(sum(float(r["net_mwh"]) for r in active))
                       if metric == "ABS_NET_MWH" else sum(float(r["absolute_gross_mwh"]) for r in active))
        elif family == "VALUATION_EXPOSURE":
            field = "net_value_eur" if selector["currency"] == "EUR" else "net_value_chf"
            for row in valued:
                if row[field] is None or not math.isfinite(row[field]):
                    raise _Failure("numeric_finiteness", f"Invalid valuation for {row['contract_id']}")
            if metric == "ABS_NET_MTM":
                measure = abs(sum(float(r[field]) for r in valued))
            else:
                numerator = sum(abs(float(r[field])) for r in valued)
                measure = numerator
                if metric == "MTM_CONCENTRATION":
                    denominator = coverage(family, "PORTFOLIO", str(base["portfolio_id"]))
                    denominator_status = denominator["coverage_status"]
                    portfolio = [
                        r for r in contracts if r["contract_status"] == "OPEN"
                        and r["risk_inclusion_flag"] == 1 and r["outcome_status"] == "VALUED"
                    ]
                    total = sum(abs(float(r[field])) for r in portfolio)
                    effective, measure, not_applicable = _concentration(
                        numerator, total, status, denominator_status, config,
                    )
        else:
            source_value, pnl, signed_stress = _risk_amount(connection, ids, selector, sources)
            if status == "UNSUPPORTED_ACTIVE":
                if source_value is not None or pnl is not None or signed_stress is not None:
                    raise _Failure("coverage_and_nullability", f"Unsupported {identifier} is not NULL")
            elif source_value is None:
                raise _Failure("coverage_and_nullability", f"Missing supported source measure for {identifier}")
            if source_value is not None:
                measure = max(0.0, source_value)
            if metric == "STRESS_LOSS":
                monitored_stress = measure

        if measure is not None and (not math.isfinite(measure) or measure < 0):
            raise _Failure("numeric_finiteness", f"Invalid measure for {identifier}")
        if not_applicable:
            evaluation = "NOT_APPLICABLE"
        elif effective == "UNSUPPORTED_ACTIVE":
            evaluation, measure = "INDETERMINATE_UNSUPPORTED", None
        elif effective == "PARTIALLY_MEASURED":
            evaluation = "INDETERMINATE_PARTIAL"
        elif effective in ("EXCLUDED_INACTIVE", "NO_ACTIVE_EXPOSURE"):
            if measure is None or not _close(measure, 0.0, config):
                raise _Failure("coverage_and_nullability", f"Inactive {identifier} does not reconcile to zero")
            evaluation, measure = effective, 0.0
        else:
            evaluation = "EVALUATED"
        utilisation = band = subset_utilisation = subset_band = None
        if evaluation == "EVALUATED":
            if measure is None:
                raise _Failure("coverage_and_nullability", f"Missing measurement for {identifier}")
            utilisation, band = _threshold(measure, definition)
        elif evaluation == "INDETERMINATE_PARTIAL" and measure is not None:
            subset_utilisation, subset_band = _threshold(measure, definition)
        elif evaluation in ("EXCLUDED_INACTIVE", "NO_ACTIVE_EXPOSURE"):
            utilisation = 0.0
        connection.execute("""
            INSERT INTO limit_monitoring_results VALUES
            (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            run_id, identifier, family, level, key, status, effective, denominator_status,
            evaluation, measure, utilisation, band, subset_utilisation, subset_band,
            source_value, pnl, signed_stress, monitored_stress,
            _json({"population": "measured_subset" if evaluation == "INDETERMINATE_PARTIAL" else "applicable"}),
        ))
        observed_band = subset_band if evaluation == "INDETERMINATE_PARTIAL" else band
        if observed_band in ("WARNING", "BREACH", "CRITICAL"):
            event_type = ("MEASURED_SUBSET_OBSERVATION" if evaluation == "INDETERMINATE_PARTIAL"
                          else f"{observed_band}_OBSERVATION")
            connection.execute(
                "INSERT INTO limit_monitoring_events VALUES (?, ?, ?, ?, ?)",
                (run_id, identifier, event_type, observed_band, stamp),
            )
            event_count += 1
    return len(manifest.document["obligations"]), len(coverage_cache), event_count


def run_limit_monitoring(
    connection: sqlite3.Connection, limit_monitoring_run_id: str, *, stage5a_run_id: str,
    config: Stage5IConfig, obligation_manifest_path: str | Path | None,
    limit_catalogue_path: str | Path | None, monitoring_cutoff_utc: str,
    historical_risk_run_id: str | None = None, parametric_run_id: str | None = None,
    volatility_run_id: str | None = None, monte_carlo_run_id: str | None = None,
    stress_scenario_run_id: str | None = None, rerun_version: int = 0,
    rerun_reason: str | None = None,
) -> LimitMonitoringRunSummary:
    """Evaluate approved obligations and retain explicit controlled-failure evidence."""
    ids = {
        "stage5a": stage5a_run_id, "historical": historical_risk_run_id,
        "parametric": parametric_run_id, "volatility": volatility_run_id,
        "monte_carlo": monte_carlo_run_id, "stress": stress_scenario_run_id,
    }
    if not isinstance(limit_monitoring_run_id, str) or not limit_monitoring_run_id.strip():
        raise ValueError("A non-empty monitoring run ID is required")
    if any(value is not None and (not isinstance(value, str) or not value.strip()) for value in ids.values()):
        raise ValueError("Source run IDs must be non-empty strings")
    if not stage5a_run_id or limit_monitoring_run_id in ids.values():
        raise ValueError("Stage 5A and independent monitoring run IDs are required")
    if isinstance(rerun_version, bool) or not isinstance(rerun_version, int) or rerun_version < 0:
        raise ValueError("rerun_version must be a non-negative integer")
    if rerun_version and (not isinstance(rerun_reason, str) or not rerun_reason.strip()):
        raise ValueError("An explicit rerun requires a reason")
    cutoff = utc_timestamp(monitoring_cutoff_utc, "monitoring_cutoff_utc")
    monitoring_cutoff_utc = cutoff.isoformat(timespec="microseconds").replace("+00:00", "Z")
    if (config.configuration_version != "stage5i-1.0"
            or hashlib.sha256(config.configuration_snapshot.encode()).hexdigest() != config.configuration_hash
            or json.loads(config.configuration_snapshot) != {
                "stage": "5I", "configuration_version": "stage5i-1.0",
                "absolute_tolerance": 1e-9, "relative_tolerance": 1e-10,
            } or config.absolute_tolerance != 1e-9 or config.relative_tolerance != 1e-10):
        raise ValueError("Invalid Stage 5I configuration")
    if connection.in_transaction or connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise ValueError("Stage 5I requires foreign keys enabled and no active transaction")
    stamp = datetime.now(timezone.utc).isoformat()
    connection.execute("BEGIN IMMEDIATE")
    try:
        connection.execute("""
            INSERT INTO limit_monitoring_run_summary (
                limit_monitoring_run_id, requested_lineage_json, configuration_hash, configuration_snapshot,
                monitoring_cutoff_utc, rerun_version, rerun_reason, run_status, started_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'RUNNING', ?)
        """, (limit_monitoring_run_id, _json(ids), config.configuration_hash, config.configuration_snapshot,
              monitoring_cutoff_utc, rerun_version, rerun_reason, stamp))
        connection.executemany("""
            INSERT INTO limit_monitoring_inputs
            (limit_monitoring_run_id, dataset_name, presence_status, status_reason)
            VALUES (?, ?, 'NOT_EVALUATED', 'Not evaluated')
        """, [(limit_monitoring_run_id, name) for name in INPUT_DATASETS])
        connection.executemany("""
            INSERT INTO limit_monitoring_control_results VALUES (?, ?, ?, 'NOT_EVALUATED', 'Not evaluated')
        """, [(limit_monitoring_run_id, name, "BLOCKING" if name in BLOCKING_CONTROLS else "WARNING")
              for name in CONTROL_NAMES])
        passed: set[str] = set()
        failure: _Failure | None = None
        artifacts: dict[str, GovernedArtifact] = {}
        requirements: dict[str, bool] | None = None
        required: set[str] = set()
        captured: dict[str, tuple[int, str, str | None, str]] = {}
        base: dict[str, Any] | None = None
        sources: dict[str, dict[str, Any]] = {}
        obligation_count = result_count = event_count = 0
        warning = 0
        warning_evaluated = False
        try:
            for name, kind, path in (
                ("obligation_manifest", "manifest", obligation_manifest_path),
                ("limit_catalogue", "catalogue", limit_catalogue_path),
            ):
                try:
                    artifact = _load_artifact(path, kind)
                except _Failure as error:
                    missing = any(issue[2] == "MISSING_ARTIFACT" for issue in error.issues)
                    connection.execute("""
                        UPDATE limit_monitoring_inputs SET presence_status = ?,
                            status_reason = ? WHERE limit_monitoring_run_id = ? AND dataset_name = ?
                    """, ("MISSING" if missing else "NOT_EVALUATED", str(error), limit_monitoring_run_id, name))
                    raise
                artifacts[name] = artifact
                connection.execute("""
                    UPDATE limit_monitoring_inputs SET presence_status = 'PRESENT', record_count = 1,
                        content_fingerprint = ?, selection_scope = ?, status_reason = NULL
                    WHERE limit_monitoring_run_id = ? AND dataset_name = ?
                """, (artifact.fingerprint, str(path), limit_monitoring_run_id, name))
                if name == "obligation_manifest":
                    requirements = _required({row["selector"]["metric"] for row in artifact.document["obligations"]})
                    required = _required_datasets(requirements)
                    for dataset in INPUT_DATASETS:
                        if dataset not in required:
                            connection.execute("""
                                UPDATE limit_monitoring_inputs SET presence_status = 'NOT_REQUIRED',
                                    status_reason = 'Not required by the approved obligation manifest'
                                WHERE limit_monitoring_run_id = ? AND dataset_name = ?
                            """, (limit_monitoring_run_id, dataset))
            passed.add("artifact_schema_integrity")
            manifest, catalogue = artifacts["obligation_manifest"], artifacts["limit_catalogue"]
            for name in sorted(required - set(ARTIFACTS)):
                exists = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,),
                ).fetchone()
                if exists is None:
                    connection.execute("""
                        UPDATE limit_monitoring_inputs SET presence_status = 'MISSING',
                            status_reason = 'Required source table does not exist'
                        WHERE limit_monitoring_run_id = ? AND dataset_name = ?
                    """, (limit_monitoring_run_id, name))
                    raise _Failure("source_eligibility", f"Required source table {name} is missing")
            views = ["exposure_run_reconciliation"]
            if requirements["historical"]:
                views.append("historical_risk_run_reconciliation")
            if requirements["historical_results"]:
                views.append("historical_var_es_reporting")
            if requirements["parametric"]:
                views.append("parametric_risk_run_reconciliation")
            if requirements["monte_carlo"]:
                views.extend(("volatility_forecast_run_reconciliation", "monte_carlo_risk_run_reconciliation"))
            if requirements["stress"]:
                views.append("stress_scenario_run_reconciliation")
            for view in views:
                if connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'view' AND name = ?", (view,),
                ).fetchone() is None:
                    raise _Failure("source_eligibility", f"Required source view {view} is missing")
            for name, table, column in (
                ("stage5a", "exposure_run_summary", "run_id"),
                ("historical", "historical_risk_run_summary", "run_id"),
                ("parametric", "parametric_risk_run_summary", "parametric_run_id"),
                ("volatility", "volatility_forecast_run_summary", "volatility_run_id"),
                ("monte_carlo", "monte_carlo_risk_run_summary", "monte_carlo_run_id"),
                ("stress", "stress_scenario_run_summary", "stress_scenario_run_id"),
            ):
                if table not in required:
                    continue
                exists = ids[name] is not None and connection.execute(
                    f"SELECT 1 FROM {table} WHERE {column} = ?", (ids[name],),
                ).fetchone() is not None
                if not exists:
                    connection.execute("""
                        UPDATE limit_monitoring_inputs SET presence_status = 'MISSING',
                            source_run_id = ?, status_reason = 'Required source run does not exist'
                        WHERE limit_monitoring_run_id = ? AND dataset_name = ?
                    """, (ids[name], limit_monitoring_run_id, table))
                    raise _Failure("source_eligibility", f"Required {name} source run is missing")
            base, sources = _source_lineage(connection, ids, requirements)
            passed.update(("lineage_consistency", "source_eligibility"))
            definitions = _select_definitions(manifest, catalogue, base["valuation_date"], cutoff)
            passed.update(("approval_integrity", "definition_dates_and_conflicts", "obligation_completeness"))
            identity = _json({
                "ids": ids, "configuration_hash": config.configuration_hash,
                "manifest_hash": manifest.fingerprint, "catalogue_hash": catalogue.fingerprint,
                "monitoring_cutoff_utc": monitoring_cutoff_utc,
            })
            previous = connection.execute("""
                SELECT MAX(rerun_version) FROM limit_monitoring_run_summary
                WHERE execution_identity = ? AND run_status = 'SUCCESS'
            """, (identity,)).fetchone()[0]
            expected_version = 0 if previous is None else int(previous) + 1
            if rerun_version != expected_version:
                raise _Failure("lineage_consistency", f"Duplicate execution key; expected rerun_version {expected_version}")
            connection.execute("""
                UPDATE limit_monitoring_run_summary SET stage5a_run_id = ?, historical_risk_run_id = ?,
                    parametric_run_id = ?, volatility_run_id = ?, monte_carlo_run_id = ?, stress_scenario_run_id = ?,
                    need_historical = ?, need_parametric = ?, need_monte_carlo = ?, need_stress = ?,
                    manifest_hash = ?, manifest_snapshot = ?, catalogue_hash = ?, catalogue_snapshot = ?,
                    execution_identity = ?, valuation_date = ?, portfolio_id = ?, is_retrospective = ?
                WHERE limit_monitoring_run_id = ?
            """, (
                ids["stage5a"], ids["historical"], ids["parametric"], ids["volatility"], ids["monte_carlo"],
                ids["stress"], int(requirements["historical"]), int(requirements["parametric"]),
                int(requirements["monte_carlo"]), int(requirements["stress"]),
                manifest.fingerprint, manifest.snapshot, catalogue.fingerprint, catalogue.snapshot,
                identity, base["valuation_date"], base["portfolio_id"],
                int(cutoff.date().isoformat() > base["valuation_date"]), limit_monitoring_run_id,
            ))
            captured = _capture(connection, ids, base, sources, required)
            for name, (count, digest, source_id, scope) in captured.items():
                connection.execute("""
                    UPDATE limit_monitoring_inputs SET presence_status = 'PRESENT', record_count = ?,
                        content_fingerprint = ?, source_run_id = ?, selection_scope = ?, status_reason = NULL
                    WHERE limit_monitoring_run_id = ? AND dataset_name = ?
                """, (count, digest, source_id, scope, limit_monitoring_run_id, name))
            _check_upstream_provenance(connection, ids, requirements, captured)
            passed.add("input_provenance_integrity")
            if requirements["monte_carlo"]:
                warning = int(sources["monte_carlo"]["warning_control_count"] > 0)
            warning_evaluated = True
            connection.execute("SAVEPOINT stage5i_calculation")
            try:
                obligation_count, coverage_count, event_count = _calculate(
                    connection, limit_monitoring_run_id, ids, base, sources, manifest,
                    definitions, config, stamp,
                )
                result_count = obligation_count
                counts = connection.execute("""
                    SELECT
                      (SELECT COUNT(*) FROM limit_monitoring_obligations WHERE limit_monitoring_run_id = ?),
                      (SELECT COUNT(*) FROM limit_monitoring_definitions WHERE limit_monitoring_run_id = ?),
                      (SELECT COUNT(*) FROM limit_monitoring_group_coverage WHERE limit_monitoring_run_id = ?),
                      (SELECT COUNT(*) FROM limit_monitoring_results WHERE limit_monitoring_run_id = ?),
                      (SELECT COUNT(*) FROM limit_monitoring_events WHERE limit_monitoring_run_id = ?)
                """, (limit_monitoring_run_id,) * 5).fetchone()
                if counts != (obligation_count, obligation_count, coverage_count, result_count, event_count):
                    raise _Failure("output_reconciliation", "Result, coverage, or event counts do not reconcile")
                passed.update((
                    "group_population_integrity", "metric_unit_compatibility", "coverage_and_nullability",
                    "concentration_reconciliation", "numeric_finiteness", "evaluation_reconciliation",
                    "output_reconciliation",
                ))
                if captured != _capture(connection, ids, base, sources, required):
                    raise _Failure("input_provenance_integrity", "Source fingerprints changed during monitoring")
                if (_load_artifact(obligation_manifest_path, "manifest").fingerprint != manifest.fingerprint
                        or _load_artifact(limit_catalogue_path, "catalogue").fingerprint != catalogue.fingerprint):
                    raise _Failure("input_provenance_integrity", "Governed artifact changed during monitoring")
            except _Failure:
                connection.execute("ROLLBACK TO SAVEPOINT stage5i_calculation")
                raise
            finally:
                connection.execute("RELEASE SAVEPOINT stage5i_calculation")
        except _Failure as error:
            failure = error
            obligation_count = result_count = event_count = 0
        if failure is not None:
            for index, (obligation_id, limit_id, code, evidence) in enumerate(failure.issues, 1):
                connection.execute(
                    "INSERT INTO limit_monitoring_definition_issues VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (limit_monitoring_run_id, index, obligation_id, limit_id, code, evidence, stamp),
                )
        for name in BLOCKING_CONTROLS:
            status = "FAIL" if failure is not None and failure.control == name else (
                "PASS" if name in passed else "NOT_EVALUATED"
            )
            evidence = str(failure) if status == "FAIL" else ("Reconciled" if status == "PASS" else "Not evaluated")
            connection.execute("""
                UPDATE limit_monitoring_control_results SET status = ?, evidence = ?
                WHERE limit_monitoring_run_id = ? AND control_name = ?
            """, (status, evidence, limit_monitoring_run_id, name))
        connection.execute("""
            UPDATE limit_monitoring_control_results SET status = ?, evidence = ?
            WHERE limit_monitoring_run_id = ? AND control_name = 'monte_carlo_stability'
        """, (
            "WARN" if warning else ("PASS" if warning_evaluated else "NOT_EVALUATED"),
            ("Stage 5F reported a stability warning" if warning else
             "No applicable stability warning" if warning_evaluated else "Not evaluated"),
            limit_monitoring_run_id,
        ))
        run_status = "FAILED" if failure else "SUCCESS"
        connection.execute("""
            UPDATE limit_monitoring_run_summary SET run_status = ?, completed_at = ?, blocking_control_count = ?,
                warning_control_count = ?, is_reconciled = ? WHERE limit_monitoring_run_id = ?
        """, (run_status, stamp, int(failure is not None), warning, int(failure is None), limit_monitoring_run_id))
        connection.commit()
        return LimitMonitoringRunSummary(
            limit_monitoring_run_id, run_status, int(failure is not None), warning,
            obligation_count, result_count, event_count, failure is None,
        )
    except BaseException:
        connection.rollback()
        raise
