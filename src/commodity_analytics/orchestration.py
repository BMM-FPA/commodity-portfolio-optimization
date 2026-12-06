"""Create a fresh synthetic database and optionally execute through Stage 5D."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib
import importlib.metadata
import json
from pathlib import Path
import platform
import re
import sqlite3
import sys
import tomllib
from typing import Any, Literal

from commodity_analytics import (
    exposure_engine, historical_risk, parametric_risk, pnl_replay,
    valuation_controls, valuation_engine,
)
from commodity_analytics.config import load_stage2a_config
from commodity_analytics.generate_contracts import GENERATOR_VERSION as CONTRACT_VERSION
from commodity_analytics.generate_curves import GENERATOR_VERSION as CURVE_VERSION
from commodity_analytics.generate_fx import GENERATOR_VERSION as FX_VERSION
from commodity_analytics.generate_spot import GENERATOR_VERSION as SPOT_VERSION
from commodity_analytics.orchestration_inputs import (
    DATASETS, REFERENCES, MARKET_RULE_IDENTITY, InputInfrastructureError, _fingerprint,
    populate_generated_inputs,
)
from commodity_analytics.stage3_config import load_stage3_config
from commodity_analytics.stage4_config import load_stage4_config
from commodity_analytics.stage4_2_config import load_stage4_2_config
from commodity_analytics.stage5_config import load_stage5a_config
from commodity_analytics.stage5b_config import load_stage5b_config
from commodity_analytics.stage5c_config import load_stage5c_config
from commodity_analytics.stage5d_config import load_stage5d_config
from commodity_analytics.valuation_models import ValuationInputProvenance, ValuationRunMetadata


ROOT = Path(__file__).resolve().parents[2]
STEPS = (
    "MIGRATIONS", "STAGE_2A_INPUTS", "STAGE_3_INPUTS", "STAGE_4_1_PREFLIGHT",
    "STAGE_4_2_VALUATION", "STAGE_5A_EXPOSURE", "STAGE_5B_PNL_REPLAY",
    "STAGE_5C_HISTORICAL_RISK", "STAGE_5C_1_COVERAGE", "STAGE_5D_PARAMETRIC_RISK",
    "STAGE_5E_VOLATILITY", "STAGE_5F_MONTE_CARLO", "STAGE_5G_STRESS",
    "STAGE_5H_ATTRIBUTION", "STAGE_5I_LIMIT_MONITORING", "STAGE_5J_HEDGE_OPTIMISATION",
    "FINAL_ACCEPTANCE",
)
ORDERS = {name: index for index, name in enumerate(STEPS, 1)}
DEPENDENCIES = {
    "STAGE_2A_INPUTS": ("MIGRATIONS",),
    "STAGE_3_INPUTS": ("STAGE_2A_INPUTS",),
    "STAGE_4_1_PREFLIGHT": ("STAGE_3_INPUTS",),
    "STAGE_4_2_VALUATION": ("STAGE_4_1_PREFLIGHT",),
    "STAGE_5A_EXPOSURE": ("STAGE_4_2_VALUATION",),
    "STAGE_5B_PNL_REPLAY": ("STAGE_5A_EXPOSURE",),
    "STAGE_5C_HISTORICAL_RISK": ("STAGE_5B_PNL_REPLAY",),
    "STAGE_5C_1_COVERAGE": ("STAGE_5C_HISTORICAL_RISK",),
    "STAGE_5D_PARAMETRIC_RISK": ("STAGE_4_2_VALUATION", "STAGE_5A_EXPOSURE", "STAGE_5B_PNL_REPLAY", "STAGE_5C_1_COVERAGE"),
    "STAGE_5E_VOLATILITY": ("STAGE_5D_PARAMETRIC_RISK",),
    "STAGE_5F_MONTE_CARLO": ("STAGE_5E_VOLATILITY",),
    "STAGE_5G_STRESS": ("STAGE_5D_PARAMETRIC_RISK",),
    "STAGE_5H_ATTRIBUTION": ("STAGE_5D_PARAMETRIC_RISK",),
    "STAGE_5I_LIMIT_MONITORING": ("STAGE_5A_EXPOSURE",),
    "STAGE_5J_HEDGE_OPTIMISATION": ("STAGE_5D_PARAMETRIC_RISK",),
    "FINAL_ACCEPTANCE": STEPS[:-1],
}
MIGRATION_NAMES = (
    "001_schema.sql", "002_views.sql", "003_stage3_schema.sql",
    "004_valuation_foundation.sql", "005_valuation_results.sql",
    "006_exposure_foundation.sql", "007_historical_pnl_replay.sql",
    "008_historical_var_es.sql", "009_historical_risk_group_coverage.sql",
    "010_parametric_var_es.sql", "011_volatility_covariance_forecast.sql",
    "012_monte_carlo_var_es.sql", "013_stress_scenario_analysis.sql",
    "014_historical_replay_pnl_attribution.sql", "015_position_risk_limit_monitoring.sql",
    "016_hedge_optimisation.sql", "017_orchestration.sql",
)


class OrchestrationError(RuntimeError):
    """A fresh-database orchestration precondition or control failed."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _cutoff(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError) as error:
        raise ValueError("Monitoring cutoff must be an ISO-8601 UTC timestamp") from error
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError("Monitoring cutoff must be an ISO-8601 UTC timestamp")
    return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _migrations(directory: Path) -> list[dict[str, Any]]:
    files = [path for path in directory.iterdir() if path.suffix.lower() == ".sql"]
    for path in files:
        if not path.is_file() or not re.fullmatch(r"[0-9]{3}_[a-z0-9_]+\.sql", path.name):
            raise OrchestrationError(f"Invalid migration filename: {path.name}")
    numbers = [int(path.name[:3]) for path in files]
    if sorted(numbers) != list(range(1, 18)) or len(set(numbers)) != len(numbers):
        raise OrchestrationError("Migration numbers must occur exactly once from 001 through 017")
    ordered = sorted(files, key=lambda path: int(path.name[:3]))
    if tuple(path.name for path in ordered) != MIGRATION_NAMES:
        raise OrchestrationError("Migration filenames differ from the approved 001-017 inventory")
    result = []
    for position, path in enumerate(ordered, 1):
        contents = path.read_bytes()
        text = contents.decode("utf-8")
        result.append({"filename": path.name, "number": position, "position": position,
                       "sha256": hashlib.sha256(contents).hexdigest(), "status": "PENDING",
                       "diagnostic": None, "path": str(path), "text": text})
    return result


def _environment() -> dict[str, str]:
    result = {
        "python": sys.version, "sqlite": sqlite3.sqlite_version,
        "operating_system": platform.platform(), "architecture": platform.machine(),
        "implementation": "commodity_analytics.orchestration",
    }
    for package in ("numpy", "highspy", "commodity-portfolio-optimization"):
        try:
            result[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            result[package] = "not installed"
    if result["highspy"] != "not installed":
        result["highs"] = importlib.import_module("highspy").Highs().version()
    else:
        result["highs"] = "not installed"
    return result


def _initialise(connection: sqlite3.Connection, run_id: str, cutoff: str,
                migrations: list[dict[str, Any]], started: str) -> None:
    connection.execute(
        """INSERT INTO orchestration_runs
           (orchestration_run_id, status, monitoring_cutoff_utc, started_at, environment_evidence)
           VALUES (?, 'RUNNING', ?, ?, ?)""",
        (run_id, cutoff, started, json.dumps(_environment(), sort_keys=True, separators=(",", ":"))),
    )
    connection.executemany(
        "INSERT INTO orchestration_steps (orchestration_run_id, step_name, step_order, status) VALUES (?, ?, ?, 'PENDING')",
        [(run_id, name, ORDERS[name]) for name in STEPS],
    )
    connection.executemany(
        "INSERT INTO orchestration_step_dependencies VALUES (?, ?, ?)",
        [(run_id, step, dependency) for step, dependencies in DEPENDENCIES.items() for dependency in dependencies],
    )
    for migration in migrations:
        connection.execute(
            """INSERT INTO orchestration_inputs
               (orchestration_run_id, input_name, input_kind, selection_scope, presence_status,
                record_count, content_fingerprint, snapshot, source_reference)
               VALUES (?, ?, 'MIGRATION', ?, 'PRESENT', 1, ?, ?, ?)""",
            (run_id, f"migration:{migration['filename']}",
             f"number={migration['number']:03d}; position={migration['position']}; status={migration['status']}",
             migration["sha256"], migration["text"], migration["path"]),
        )
    evidence = [{key: value for key, value in item.items() if key not in ("text", "path")} for item in migrations]
    connection.execute(
        """UPDATE orchestration_steps SET status='SUCCESS', started_at=?, completed_at=?, evidence=?
           WHERE orchestration_run_id=? AND step_name='MIGRATIONS'""",
        (started, _now(), json.dumps(evidence, sort_keys=True, separators=(",", ":")), run_id),
    )


def _verify_population(connection: sqlite3.Connection, run_id: str,
                       results: dict[str, dict[str, object]]) -> None:
    if set(results) != set(DATASETS):
        raise OrchestrationError("Generated dataset set does not match the Stage 2A/3 contract")
    for table, (columns, ordering) in DATASETS.items():
        count, digest = _fingerprint(connection.execute(
            f"SELECT {', '.join(columns.split())} FROM {table} ORDER BY {', '.join(ordering.split())}"
        ))
        result = results[table]
        evidence = connection.execute(
            "SELECT presence_status, record_count, content_fingerprint FROM orchestration_inputs WHERE orchestration_run_id=? AND input_name=?",
            (run_id, table),
        ).fetchone()
        if (result["configured_or_expected"] != count or result["generated"] != count
                or result["persisted"] != count or result["fingerprint"] != digest
                or evidence != ("PRESENT", count, digest)):
            raise OrchestrationError(f"Population count or fingerprint reconciliation failed for {table}")
        controls = connection.execute(
            "SELECT control_name, status FROM orchestration_controls WHERE orchestration_run_id=? AND control_name IN (?, ?, ?)",
            (run_id, f"{table}:expected_count", f"{table}:persisted_count", f"{table}:fingerprint"),
        ).fetchall()
        if len(controls) != 3 or any(status != "PASS" for _, status in controls):
            raise OrchestrationError(f"Population controls are missing or failed for {table}")
    inputs = dict(connection.execute(
        "SELECT input_name, snapshot FROM orchestration_inputs WHERE orchestration_run_id=? AND input_kind='CONFIGURATION' AND presence_status='PRESENT'",
        (run_id,),
    ))
    if set(inputs) != {"stage2a_config", "stage3_config", "seed_config"}:
        raise OrchestrationError("Configuration provenance is incomplete")
    for name, snapshot in inputs.items():
        recorded = connection.execute(
            "SELECT content_fingerprint FROM orchestration_inputs WHERE orchestration_run_id=? AND input_name=?",
            (run_id, name),
        ).fetchone()[0]
        if hashlib.sha256(snapshot.encode("utf-8")).hexdigest() != recorded:
            raise OrchestrationError(f"Configuration fingerprint mismatch: {name}")
    seeds = tomllib.loads(inputs["seed_config"])["seeds"]
    for name in ("calendar_seed", "fx_seed", "spot_seed", "forward_curve_seed",
                 "contract_seed", "schedule_seed", "counterparty_seed"):
        row = connection.execute(
            "SELECT snapshot, content_fingerprint FROM orchestration_inputs WHERE orchestration_run_id=? AND input_name=? AND presence_status='PRESENT'",
            (run_id, name),
        ).fetchone()
        if (row is None or json.loads(row[0]) != {"name": name, "value": seeds[name]}
                or hashlib.sha256(row[0].encode("utf-8")).hexdigest() != row[1]):
            raise OrchestrationError(f"Seed provenance mismatch: {name}")
    market_source = connection.execute(
        "SELECT source_reference FROM orchestration_inputs WHERE orchestration_run_id=? AND input_name='markets'",
        (run_id,),
    ).fetchone()
    if (market_source is None or MARKET_RULE_IDENTITY not in market_source[0]
            or "Stage 6 governance: is_synthetic=1" not in market_source[0]
            or connection.execute("SELECT COUNT(*) FROM markets WHERE is_synthetic <> 1 OR is_synthetic IS NULL").fetchone()[0]):
        raise OrchestrationError("Governed synthetic market evidence is invalid")
    statuses = connection.execute(
        "SELECT step_name, status FROM orchestration_steps WHERE orchestration_run_id=? AND step_name IN ('STAGE_2A_INPUTS', 'STAGE_3_INPUTS') ORDER BY step_order",
        (run_id,),
    ).fetchall()
    if statuses != [("STAGE_2A_INPUTS", "SUCCESS"), ("STAGE_3_INPUTS", "SUCCESS")]:
        raise OrchestrationError("Input steps did not both succeed")
    if not connection.execute(
        "SELECT 1 FROM orchestration_step_dependencies WHERE orchestration_run_id=? AND step_name='STAGE_3_INPUTS' AND depends_on_step_name='STAGE_2A_INPUTS'",
        (run_id,),
    ).fetchone():
        raise OrchestrationError("Stage 3 input dependency is missing")
    if (connection.execute("SELECT COUNT(*) FROM stage3_reconciliation").fetchone()[0] == 0
            or connection.execute("SELECT COUNT(*) FROM stage3_reconciliation WHERE is_reconciled <> 1").fetchone()[0]):
        raise OrchestrationError("Stage 3 native reconciliation failed")
    if connection.execute(
        "SELECT COUNT(*) FROM orchestration_controls WHERE orchestration_run_id=? AND status <> 'PASS'",
        (run_id,),
    ).fetchone()[0]:
        raise OrchestrationError("A blocking orchestration control did not pass")
    violations = connection.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise OrchestrationError(f"Foreign-key reconciliation failed: {violations[:5]}")


def _record_failure(connection: sqlite3.Connection, run_id: str, error: Exception) -> None:
    diagnostic = f"{type(error).__name__}: {error}"
    if not connection.in_transaction:
        raise OrchestrationError(f"Population failed ({diagnostic}); transaction unavailable, failure evidence not retained") from error
    input_steps = connection.execute(
        """SELECT step_name, status, started_at, failure_diagnostic FROM orchestration_steps
           WHERE orchestration_run_id=? AND step_name IN ('STAGE_2A_INPUTS', 'STAGE_3_INPUTS')""",
        (run_id,),
    ).fetchall()
    failed = [(name, start, reason) for name, status, start, reason in input_steps if status == "FAILED"]
    active = "STAGE_3_INPUTS" if any(row[0] == "STAGE_3_INPUTS" for row in failed) else "STAGE_2A_INPUTS"
    if not failed and any(name == "STAGE_3_INPUTS" and status == "SUCCESS"
                          for name, status, _, _ in input_steps):
        active = "STAGE_3_INPUTS"
    retained = connection.execute(
        """SELECT orchestration_run_id, input_name, input_kind, selection_scope, presence_status,
                  record_count, content_fingerprint, snapshot, source_reference, status_reason
           FROM orchestration_inputs WHERE orchestration_run_id=? AND input_kind IN ('CONFIGURATION', 'SEED')""",
        (run_id,),
    ).fetchall()
    connection.rollback()
    try:
        connection.execute("BEGIN")
        connection.executemany("INSERT INTO orchestration_inputs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", retained)
        stamp = _now()
        started = {name: (start, reason) for name, start, reason in failed}
        observed_starts = {name: start for name, _, start, _ in input_steps}
        if active == "STAGE_3_INPUTS" and "STAGE_2A_INPUTS" not in started:
            started["STAGE_2A_INPUTS"] = (observed_starts["STAGE_2A_INPUTS"] or stamp,
                                         f"Atomic input population rolled back: {diagnostic}")
        started.setdefault(active, (observed_starts[active] or stamp, diagnostic))
        for name, (start, reason) in started.items():
            connection.execute(
                """UPDATE orchestration_steps SET status='FAILED', started_at=?, completed_at=?, failure_diagnostic=?
                   WHERE orchestration_run_id=? AND step_name=?""",
                (start, stamp, reason, run_id, name),
            )
        connection.execute(
            """INSERT INTO orchestration_controls
               (orchestration_run_id, step_name, control_name, status, expected_value, observed_value, evidence)
               VALUES (?, ?, 'population', 'FAIL', 'complete atomic input population', ?, ?)""",
            (run_id, active, diagnostic, diagnostic),
        )
        connection.execute(
            """UPDATE orchestration_steps SET status='BLOCKED', completed_at=?, failure_diagnostic=?
               WHERE orchestration_run_id=? AND status='PENDING'""",
            (stamp, f"No in-place retry after {active} failed: {diagnostic}", run_id),
        )
        connection.execute(
            """UPDATE orchestration_runs SET status='FAILED', completed_at=?, failure_phase=?, failure_diagnostic=?
               WHERE orchestration_run_id=? AND status='RUNNING'""",
            (stamp, active, diagnostic, run_id),
        )
        connection.commit()
    except sqlite3.Error as evidence_error:
        connection.rollback()
        raise OrchestrationError(
            f"Population failed ({diagnostic}); failure evidence could not be committed: {evidence_error}"
        ) from evidence_error


ANALYTICAL_STEPS = STEPS[3:10]
NATIVE_OUTPUTS = {
    "STAGE_4_1_PREFLIGHT": ("run_manifest", "validation_results"),
    "STAGE_4_2_VALUATION": (
        "run_manifest", "valuation_runs", "valuation_run_inputs", "valuation_run_summary",
        "valuation_contract_results", "valuation_delivery_results", "validation_results",
    ),
    "STAGE_5A_EXPOSURE": (
        "exposure_run_summary", "contract_exposures", "exposure_aggregations", "exposure_control_results",
    ),
    "STAGE_5B_PNL_REPLAY": (
        "pnl_run_summary", "pnl_run_inputs", "pnl_scenarios", "contract_pnl_results",
        "pnl_aggregations", "pnl_control_results",
    ),
    "STAGE_5C_HISTORICAL_RISK": (
        "historical_risk_run_summary", "historical_risk_inputs", "historical_var_es",
        "historical_risk_control_results", "historical_risk_group_coverage",
    ),
    "STAGE_5C_1_COVERAGE": (),
    "STAGE_5D_PARAMETRIC_RISK": (
        "parametric_risk_run_summary", "parametric_risk_inputs", "parametric_risk_factors",
        "parametric_factor_covariance", "parametric_risk_group_coverage", "parametric_group_sensitivities",
        "parametric_var_es", "parametric_interaction_scenarios", "parametric_interaction_summary",
        "parametric_risk_control_results",
    ),
}


def _record_configuration(connection: sqlite3.Connection, run_id: str, name: str, path: Path) -> None:
    data = path.read_bytes()
    text = data.decode("utf-8")
    connection.execute(
        """INSERT INTO orchestration_inputs
           (orchestration_run_id, input_name, input_kind, selection_scope, presence_status,
            record_count, content_fingerprint, snapshot, source_reference)
           VALUES (?, ?, 'CONFIGURATION', 'complete UTF-8 file', 'PRESENT', 1, ?, ?, ?)""",
        (run_id, name, hashlib.sha256(data).hexdigest(), text, str(path.resolve())),
    )


def _native_fingerprint(connection: sqlite3.Connection, table: str, native_id: str) -> tuple[int, str]:
    if table not in {name for tables in NATIVE_OUTPUTS.values() for name in tables}:
        raise OrchestrationError(f"Unknown native source table {table}")
    columns = connection.execute(f"PRAGMA table_info({table})").fetchall()
    primary_key = [row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]]
    if not primary_key:
        raise OrchestrationError(f"Missing primary key for native source {table}")
    key = "parametric_run_id" if table.startswith("parametric_") else "run_id"
    return _fingerprint(connection.execute(
        f"SELECT * FROM {table} WHERE {key}=? ORDER BY {', '.join(primary_key)}", (native_id,)
    ))


def _snapshot_native(connection: sqlite3.Connection, run_id: str, step: str, native_id: str) -> None:
    for table in NATIVE_OUTPUTS[step]:
        count, digest = _native_fingerprint(connection, table, native_id)
        connection.execute(
            """INSERT INTO orchestration_inputs
               (orchestration_run_id, input_name, input_kind, selection_scope, presence_status,
                record_count, content_fingerprint, snapshot, source_reference)
               VALUES (?, ?, 'NATIVE_OUTPUT', ?, 'PRESENT', ?, ?, ?, ?)""",
            (run_id, f"native:{step}:{table}", f"table={table}; native_run_id={native_id}; primary-key order",
             count, digest, json.dumps({"table": table, "run_id": native_id}, sort_keys=True),
             f"sqlite:{table}"),
        )


def _verify_sources(connection: sqlite3.Connection, run_id: str) -> None:
    for table, (columns, ordering) in {**DATASETS, **REFERENCES}.items():
        expected = connection.execute(
            """SELECT record_count, content_fingerprint FROM orchestration_inputs
               WHERE orchestration_run_id=? AND input_name=? AND presence_status='PRESENT'""",
            (run_id, table),
        ).fetchone()
        observed = _fingerprint(connection.execute(
            f"SELECT {', '.join(columns.split())} FROM {table} ORDER BY {', '.join(ordering.split())}"
        ))
        if expected != observed:
            raise OrchestrationError(f"Generated source fingerprint changed: {table}")
    for name, digest, snapshot, source in connection.execute(
        """SELECT input_name, content_fingerprint, snapshot, source_reference
           FROM orchestration_inputs WHERE orchestration_run_id=? AND input_kind='CONFIGURATION'""",
        (run_id,),
    ).fetchall():
        if (hashlib.sha256(snapshot.encode("utf-8")).hexdigest() != digest
                or hashlib.sha256(Path(source).read_bytes()).hexdigest() != digest):
            raise OrchestrationError(f"Configuration fingerprint changed: {name}")
    seed_snapshot = connection.execute(
        "SELECT snapshot FROM orchestration_inputs WHERE orchestration_run_id=? AND input_name='seed_config'",
        (run_id,),
    ).fetchone()
    if seed_snapshot is None:
        raise OrchestrationError("Seed configuration evidence is missing")
    seeds = tomllib.loads(seed_snapshot[0])["seeds"]
    seed_records = connection.execute(
        """SELECT input_name, snapshot, content_fingerprint FROM orchestration_inputs
           WHERE orchestration_run_id=? AND input_kind='SEED' AND presence_status='PRESENT'""",
        (run_id,),
    ).fetchall()
    if {record[0] for record in seed_records} != set(seeds):
        raise OrchestrationError("Seed evidence is incomplete")
    for name, snapshot, digest in seed_records:
        if (json.loads(snapshot) != {"name": name, "value": seeds[name]}
                or hashlib.sha256(snapshot.encode("utf-8")).hexdigest() != digest):
            raise OrchestrationError(f"Seed fingerprint changed: {name}")
    for name, count, digest, snapshot in connection.execute(
        """SELECT input_name, record_count, content_fingerprint, snapshot
           FROM orchestration_inputs WHERE orchestration_run_id=? AND input_kind='NATIVE_OUTPUT'""",
        (run_id,),
    ).fetchall():
        scope = json.loads(snapshot)
        if _native_fingerprint(connection, scope["table"], scope["run_id"]) != (count, digest):
            raise OrchestrationError(f"Native source fingerprint changed: {name}")
    valuation_inputs = connection.execute(
        """SELECT input_name, record_count, content_fingerprint, snapshot
           FROM orchestration_inputs WHERE orchestration_run_id=? AND input_kind='VALUATION_PREFLIGHT'""",
        (run_id,),
    ).fetchall()
    scope_row = connection.execute(
        """SELECT snapshot, content_fingerprint FROM orchestration_inputs
           WHERE orchestration_run_id=? AND input_name='stage4_1:scope'""", (run_id,)
    ).fetchone()
    if scope_row is not None:
        scope_snapshot, scope_digest = scope_row
        if hashlib.sha256(scope_snapshot.encode("utf-8")).hexdigest() != scope_digest:
            raise OrchestrationError("Stage 4.1 scope fingerprint changed")
        valuation_scope = json.loads(scope_snapshot)
        if {row[0] for row in valuation_inputs} != {
            "stage4_1:CONTRACTS", "stage4_1:FORWARD_CURVES", "stage4_1:SPOT_SETTLEMENT", "stage4_1:FX_RATES"
        }:
            raise OrchestrationError("Stage 4.1 input provenance is incomplete")
    elif valuation_inputs:
        raise OrchestrationError("Stage 4.1 scope evidence is missing")
    for name, count, digest, snapshot in valuation_inputs:
        scope = json.loads(snapshot)
        table, field = {
            "CONTRACTS": ("contracts", "portfolio_id"),
            "FORWARD_CURVES": ("forward_curves", "valuation_date"),
            "SPOT_SETTLEMENT": ("spot_prices", "price_date"),
            "FX_RATES": ("fx_rates", "fx_date"),
        }[scope["dataset_name"]]
        value = scope["portfolio_id"] if table == "contracts" else scope["as_of_date"]
        columns, ordering = DATASETS[table]
        observed = _fingerprint(connection.execute(
            f"SELECT {', '.join(columns.split())} FROM {table} WHERE {field}=? ORDER BY {', '.join(ordering.split())}",
            (value,),
        ))
        version, seed_name = {
            "CONTRACTS": (CONTRACT_VERSION, "contract_seed"),
            "FORWARD_CURVES": (CURVE_VERSION, "forward_curve_seed"),
            "SPOT_SETTLEMENT": (SPOT_VERSION, "spot_seed"),
            "FX_RATES": (FX_VERSION, "fx_seed"),
        }[scope["dataset_name"]]
        if (observed != (count, digest) or scope["record_count"] != count
                or scope["content_fingerprint"] != digest or name != f"stage4_1:{scope['dataset_name']}"
                or scope["run_id"] != f"{run_id}:4.1" or scope["source_version"] != version
                or scope["seed_id"] != seeds[seed_name]
                or scope["portfolio_id"] != valuation_scope["portfolio_id"]
                or scope["as_of_date"] != valuation_scope["valuation_date"]):
            raise OrchestrationError(f"Valuation preflight source fingerprint changed: {name}")
    if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise OrchestrationError("Foreign-key enforcement is disabled")
    violations = connection.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise OrchestrationError(f"Foreign-key reconciliation failed: {violations[:5]}")


def _verify_native(connection: sqlite3.Connection, step: str, native_id: str) -> dict[str, object]:
    if step == "STAGE_4_1_PREFLIGHT":
        manifest = connection.execute(
            "SELECT stage, run_status FROM run_manifest WHERE run_id=?", (native_id,)
        ).fetchone()
        controls, failures = connection.execute(
            """SELECT COUNT(*), COUNT(CASE WHEN severity='BLOCKING' AND status='FAIL' THEN 1 END)
               FROM validation_results WHERE run_id=?""",
            (native_id,),
        ).fetchone()
        if manifest != ("4.1", "SUCCESS") or failures or not controls:
            raise OrchestrationError("Stage 4.1 preflight failed or its manifest is invalid")
        return {"run_status": "SUCCESS", "control_count": controls, "blocking_controls": failures}
    specifications = {
        "STAGE_4_2_VALUATION": ("valuation_run_summary", "valuation_run_reconciliation", "run_id"),
        "STAGE_5A_EXPOSURE": ("exposure_run_summary", "exposure_run_reconciliation", "run_id"),
        "STAGE_5B_PNL_REPLAY": ("pnl_run_summary", "pnl_run_reconciliation", "run_id"),
        "STAGE_5C_HISTORICAL_RISK": ("historical_risk_run_summary", "historical_risk_run_reconciliation", "run_id"),
        "STAGE_5C_1_COVERAGE": ("historical_risk_run_summary", "historical_risk_group_coverage_reconciliation", "run_id"),
        "STAGE_5D_PARAMETRIC_RISK": ("parametric_risk_run_summary", "parametric_risk_run_reconciliation", "parametric_run_id"),
    }
    summary, view, key = specifications[step]
    fields = "coverage_status" if step == "STAGE_4_2_VALUATION" else "coverage_status, blocking_control_count, is_reconciled"
    row = connection.execute(f"SELECT {fields} FROM {summary} WHERE {key}=?", (native_id,)).fetchone()
    cursor = connection.execute(f"SELECT * FROM {view} WHERE {key}=?", (native_id,))
    reconciled_row = cursor.fetchone()
    reconciliation = dict(zip((column[0] for column in cursor.description), reconciled_row, strict=True)) if reconciled_row else None
    if row is None or row[0] not in ("FULL", "PARTIAL") or reconciliation is None or reconciliation["is_reconciled"] != 1:
        raise OrchestrationError(f"{step} native status or {view} reconciliation failed")
    if step == "STAGE_4_2_VALUATION":
        report = valuation_controls.verify_valuation_run(connection, native_id)
        if not report.reconciled or report.blocking_control_count or report.manifest_status != "SUCCESS":
            raise OrchestrationError("Stage 4.2 valuation verification failed")
    elif row[1:] != (0, 1):
        raise OrchestrationError(f"{step} has blocking controls or an unreconciled summary")
    if step == "STAGE_5A_EXPOSURE":
        aggregation_count, control_count, failed_count = connection.execute(
            """SELECT (SELECT COUNT(*) FROM exposure_aggregations WHERE run_id=?),
                      COUNT(*), COUNT(CASE WHEN severity='BLOCKING' AND status='FAIL' THEN 1 END)
               FROM exposure_control_results WHERE run_id=?""", (native_id, native_id)
        ).fetchone()
        expected_aggregations = connection.execute(
            "SELECT aggregation_count FROM exposure_run_summary WHERE run_id=?", (native_id,)
        ).fetchone()[0]
        if (aggregation_count != expected_aggregations
                or control_count != len(exposure_engine.EXPOSURE_CONTROL_NAMES) or failed_count):
            raise OrchestrationError("Stage 5A persisted aggregation or control counts do not reconcile")
    if step == "STAGE_5D_PARAMETRIC_RISK":
        status = connection.execute(
            "SELECT run_status FROM parametric_risk_run_summary WHERE parametric_run_id=?", (native_id,)
        ).fetchone()
        if status != ("SUCCESS",):
            raise OrchestrationError("Stage 5D native run did not succeed")
    return {"coverage_status": row[0], "reconciliation_view": view, "counts": reconciliation}


def _check_dependencies(connection: sqlite3.Connection, run_id: str, step: str) -> None:
    ancestors = {step}
    pending = [step]
    while pending:
        current = pending.pop()
        stored = {row[0] for row in connection.execute(
            """SELECT depends_on_step_name FROM orchestration_step_dependencies
               WHERE orchestration_run_id=? AND step_name=?""", (run_id, current)
        )}
        expected = set(DEPENDENCIES.get(current, ()))
        if stored != expected:
            raise OrchestrationError(f"Dependency lineage differs for {current}")
        for dependency in expected - ancestors:
            ancestors.add(dependency)
            pending.append(dependency)
    for ancestor in ancestors - {step}:
        row = connection.execute(
            "SELECT status, native_run_id FROM orchestration_steps WHERE orchestration_run_id=? AND step_name=?",
            (run_id, ancestor),
        ).fetchone()
        if row is None or row[0] != "SUCCESS":
            raise OrchestrationError(f"Upstream step is not successful: {ancestor}")
        if ancestor in ANALYTICAL_STEPS:
            expected_id = (f"{run_id}:4.1" if ancestor == "STAGE_4_1_PREFLIGHT"
                           else f"{run_id}:5D" if ancestor == "STAGE_5D_PARAMETRIC_RISK"
                           else f"{run_id}:base")
            if row[1] != expected_id:
                raise OrchestrationError(f"Incorrect native identity for {ancestor}")
    actual = connection.execute(
        """SELECT d.depends_on_step_name, s.status, s.native_run_id
           FROM orchestration_step_dependencies d JOIN orchestration_steps s
             ON s.orchestration_run_id=d.orchestration_run_id AND s.step_name=d.depends_on_step_name
           WHERE d.orchestration_run_id=? AND d.step_name=?""", (run_id, step)
    ).fetchall()
    if {row[0] for row in actual} != set(DEPENDENCIES[step]) or any(row[1] != "SUCCESS" for row in actual):
        raise OrchestrationError(f"Upstream dependencies are missing or unsuccessful for {step}")
    for dependency, _, native_id in actual:
        if dependency in ANALYTICAL_STEPS:
            _verify_native(connection, dependency, native_id)


def _preflight(
    connection: sqlite3.Connection, run_id: str, native_id: str, paths: dict[str, Path],
) -> list[ValuationInputProvenance]:
    config = load_stage4_config(paths["stage4"], paths["stage3"], paths["seeds"])
    stage3 = load_stage3_config(paths["stage3"], paths["seeds"])
    stage2 = load_stage2a_config(paths["stage2a"], paths["seeds"])
    date = config.valuation_date.isoformat()
    seeds = tomllib.loads(paths["seeds"].read_text(encoding="utf-8"))["seeds"]
    connection.execute(
        """INSERT INTO run_manifest
           (run_id, stage, generator_version, configuration_version, calendar_seed, fx_seed,
            spot_seed, forward_curve_seed, started_at, run_status)
           VALUES (?, '4.1', ?, ?, ?, ?, ?, ?, ?, 'RUNNING')""",
        (native_id, "commodity_analytics.valuation_controls", config.configuration_version,
         seeds["calendar_seed"], stage2.fx_seed, stage2.spot_seed, stage2.forward_curve_seed, _now()),
    )
    metadata: ValuationRunMetadata = {
        "run_id": native_id, "stage": "4.1", "configuration_version": config.configuration_version,
        "valuation_date": config.valuation_date, "portfolio_id": config.portfolio_id,
        "reporting_currency": config.reporting_currency, "run_status": "RUNNING",
    }
    scope_snapshot = json.dumps({
        "run_id": native_id, "stage": config.stage, "configuration_version": config.configuration_version,
        "valuation_date": date, "portfolio_id": config.portfolio_id,
        "reporting_currency": config.reporting_currency, "energy_unit": config.energy_unit,
        "commodity_price_currency": config.commodity_price_currency,
        "commodity_price_unit": config.commodity_price_unit, "fx_quote_convention": config.fx_quote_convention,
    }, sort_keys=True, separators=(",", ":"))
    connection.execute(
        """INSERT INTO orchestration_inputs
           (orchestration_run_id, input_name, input_kind, selection_scope, presence_status,
            record_count, content_fingerprint, snapshot, source_reference)
           VALUES (?, 'stage4_1:scope', 'VALUATION_SCOPE', 'complete Stage 4.1 scope',
                   'PRESENT', 1, ?, ?, 'Stage 4.1 configuration')""",
        (run_id, hashlib.sha256(scope_snapshot.encode("utf-8")).hexdigest(), scope_snapshot),
    )
    scope: tuple[tuple[Literal["CONTRACTS", "FORWARD_CURVES", "SPOT_SETTLEMENT", "FX_RATES"],
                       str, str, str, str, int, int], ...] = (
        ("CONTRACTS", "contracts", "portfolio_id", config.portfolio_id, CONTRACT_VERSION, stage3.seeds["contract_seed"], stage3.expected_contract_count),
        ("FORWARD_CURVES", "forward_curves", "valuation_date", date, CURVE_VERSION, stage2.forward_curve_seed, stage2.expected_markets * stage2.forward_maturity_count),
        ("SPOT_SETTLEMENT", "spot_prices", "price_date", date, SPOT_VERSION, stage2.spot_seed, stage2.expected_markets),
        ("FX_RATES", "fx_rates", "fx_date", date, FX_VERSION, stage2.fx_seed, 1),
    )
    provenance: list[ValuationInputProvenance] = []
    expected: dict[str, int] = {}
    for name, table, field, value, version, seed, expected_count in scope:
        columns, ordering = DATASETS[table]
        count, digest = _fingerprint(connection.execute(
            f"SELECT {', '.join(columns.split())} FROM {table} WHERE {field}=? ORDER BY {', '.join(ordering.split())}",
            (value,),
        ))
        record: ValuationInputProvenance = {
            "run_id": native_id, "dataset_name": name, "as_of_date": config.valuation_date,
            "source_version": version, "seed_id": seed, "record_count": count,
            "content_fingerprint": digest,
        }
        provenance.append(record)
        expected[name] = expected_count
        snapshot = {**record, "as_of_date": date, "portfolio_id": config.portfolio_id}
        connection.execute(
            """INSERT INTO orchestration_inputs
               (orchestration_run_id, input_name, input_kind, selection_scope, presence_status,
                record_count, content_fingerprint, snapshot, source_reference)
               VALUES (?, ?, 'VALUATION_PREFLIGHT', ?, 'PRESENT', ?, ?, ?, ?)""",
            (run_id, f"stage4_1:{name}", f"{table}.{field}={value}; columns={columns}; order={ordering}",
             count, digest, json.dumps(snapshot, sort_keys=True, separators=(",", ":")), f"sqlite:{table}"),
        )
    controls = valuation_controls.validate_valuation_preflight(config, stage3, metadata, provenance)
    controls += valuation_controls.reconcile_valuation_input_counts(provenance, expected, native_id)
    for index, control in enumerate(controls):
        connection.execute(
            """INSERT INTO validation_results
               (validation_result_id, run_id, dataset_name, check_name, severity, expected_value,
                observed_value, status, exception_message, checked_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (f"{native_id}:{index}", native_id, control["dataset_name"], control["check_name"],
             control["severity"], control["expected_value"], control["observed_value"],
             control["status"], control["exception_message"], control["checked_at"].isoformat()),
        )
    failed = [control for control in controls if control["severity"] == "BLOCKING" and control["status"] == "FAIL"]
    connection.execute(
        """UPDATE run_manifest SET run_status=?, completed_at=?, failure_message=?, generated_record_counts=?
           WHERE run_id=?""",
        ("FAILED" if failed else "SUCCESS", _now(), f"{len(failed)} blocking controls failed" if failed else None,
         json.dumps({record["dataset_name"]: record["record_count"] for record in provenance}, sort_keys=True),
         native_id),
    )
    if failed:
        raise OrchestrationError(f"Stage 4.1 preflight has {len(failed)} blocking control failure(s)")
    return provenance


def _analytical_failure(connection: sqlite3.Connection, run_id: str, step: str,
                        native_id: str, error: Exception) -> None:
    diagnostic = f"{type(error).__name__}: {error}"
    try:
        if connection.in_transaction:
            connection.commit()
        stamp = _now()
        if step in ("STAGE_4_1_PREFLIGHT", "STAGE_4_2_VALUATION"):
            connection.execute(
                """UPDATE run_manifest SET run_status='FAILED', completed_at=?, failure_message=?
                   WHERE run_id=? AND run_status='RUNNING'""",
                (stamp, diagnostic, native_id),
            )
        connection.execute(
            """UPDATE orchestration_steps SET status='FAILED', native_run_id=?,
               started_at=COALESCE(started_at, ?), completed_at=?, failure_diagnostic=?
               WHERE orchestration_run_id=? AND step_name=?""",
            (native_id, stamp, stamp, diagnostic, run_id, step),
        )
        connection.execute(
            """INSERT INTO orchestration_controls
               (orchestration_run_id, step_name, control_name, status, expected_value, observed_value, evidence)
               VALUES (?, ?, 'stage_execution', 'FAIL', 'successful reconciled stage', ?, ?)""",
            (run_id, step, diagnostic, diagnostic),
        )
        blocked = {step}
        for candidate in STEPS:
            if any(dependency in blocked for dependency in DEPENDENCIES.get(candidate, ())):
                blocked.add(candidate)
                connection.execute(
                    """UPDATE orchestration_steps SET status='BLOCKED', completed_at=?, failure_diagnostic=?
                       WHERE orchestration_run_id=? AND step_name=? AND status='PENDING'""",
                    (stamp, f"Blocked by {step}: {diagnostic}", run_id, candidate),
                )
        connection.execute(
            """UPDATE orchestration_runs SET status='FAILED', completed_at=?, failure_phase=?, failure_diagnostic=?
               WHERE orchestration_run_id=? AND status='RUNNING'""",
            (stamp, step, diagnostic, run_id),
        )
        connection.commit()
    except sqlite3.Error as evidence_error:
        connection.rollback()
        raise OrchestrationError(
            f"{step} failed ({diagnostic}); failure evidence could not be committed: {evidence_error}"
        ) from evidence_error


def _run_through_5d(connection: sqlite3.Connection, run_id: str, paths: dict[str, Path]) -> None:
    preflight_id, base_id, parametric_id = f"{run_id}:4.1", f"{run_id}:base", f"{run_id}:5D"
    identities = (preflight_id, base_id, base_id, base_id, base_id, base_id, parametric_id)
    config_names = ("stage4", "stage4_2", "stage5", "stage5b", "stage5c", None, "stage5d")
    provenance: list[ValuationInputProvenance] = []
    for step, native_id, config_name in zip(ANALYTICAL_STEPS, identities, config_names, strict=True):
        try:
            _check_dependencies(connection, run_id, step)
            _verify_sources(connection, run_id)
            if config_name:
                _record_configuration(connection, run_id, f"{config_name}_config", paths[config_name])
            connection.execute(
                """UPDATE orchestration_steps SET status='RUNNING', started_at=?, native_run_id=?
                   WHERE orchestration_run_id=? AND step_name=? AND status='PENDING'""",
                (_now(), native_id, run_id, step),
            )
            if connection.execute("SELECT changes()").fetchone()[0] != 1:
                raise OrchestrationError(f"Step {step} is not pending")
            connection.commit()
            if step == "STAGE_4_1_PREFLIGHT":
                provenance = _preflight(connection, run_id, native_id, paths)
            elif step == "STAGE_4_2_VALUATION":
                config = load_stage4_2_config(paths["stage4_2"], paths["stage4"], paths["stage3"], paths["seeds"])
                connection.execute(
                    """INSERT INTO run_manifest
                       (run_id, stage, generator_version, configuration_version, started_at, run_status)
                       VALUES (?, '4.2', 'commodity_analytics.valuation_engine', ?, ?, 'RUNNING')""",
                    (base_id, config.configuration_version, _now()),
                )
                connection.execute(
                    "INSERT INTO valuation_runs VALUES (?, ?, ?, ?, ?)",
                    (base_id, config.portfolio_id, config.valuation_date.isoformat(),
                     config.reporting_currency, config.configuration_version),
                )
                connection.executemany(
                    """INSERT INTO valuation_run_inputs
                       (run_id, dataset_name, as_of_date, source_version, seed_id, record_count, content_fingerprint)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    [(base_id, r["dataset_name"], r["as_of_date"].isoformat() if r["as_of_date"] else None,
                      r["source_version"], r["seed_id"], r["record_count"], r["content_fingerprint"])
                     for r in provenance],
                )
                connection.commit()
                valuation_engine.run_valuation(connection, base_id, config)
            elif step == "STAGE_5A_EXPOSURE":
                config = load_stage5a_config(paths["stage5"], paths["stage4_2"], paths["stage4"], paths["stage3"], paths["seeds"])
                exposure_engine.run_exposure(connection, base_id, config)
            elif step == "STAGE_5B_PNL_REPLAY":
                config = load_stage5b_config(*(paths[name] for name in ("stage5b", "stage5", "stage4_2", "stage4", "stage3", "stage2a", "seeds")))
                pnl_replay.run_pnl_replay(connection, base_id, config)
            elif step == "STAGE_5C_HISTORICAL_RISK":
                config = load_stage5c_config(*(paths[name] for name in ("stage5c", "stage5b", "stage5", "stage4_2", "stage4", "stage3", "stage2a", "seeds")))
                historical_risk.run_historical_risk(connection, base_id, config)
            elif step == "STAGE_5D_PARAMETRIC_RISK":
                config = load_stage5d_config(*(paths[name] for name in ("stage5d", "stage5c", "stage5b", "stage5", "stage4_2", "stage4", "stage3", "stage2a", "seeds")))
                parametric_risk.run_parametric_risk(connection, parametric_id, base_id, base_id, base_id, base_id, config)
            evidence = _verify_native(connection, step, native_id)
            _check_dependencies(connection, run_id, step)
            if step == "STAGE_5D_PARAMETRIC_RISK":
                lineage = connection.execute(
                    """SELECT valuation_run_id, exposure_run_id, replay_run_id, historical_risk_run_id
                       FROM parametric_risk_run_summary WHERE parametric_run_id=?""", (parametric_id,)
                ).fetchone()
                if lineage != (base_id, base_id, base_id, base_id):
                    raise OrchestrationError("Stage 5D upstream run lineage does not match the base run")
            _verify_sources(connection, run_id)
            _snapshot_native(connection, run_id, step, native_id)
            connection.execute(
                """INSERT INTO orchestration_controls
                   (orchestration_run_id, step_name, control_name, status, expected_value, observed_value, evidence)
                   VALUES (?, ?, 'stage_execution', 'PASS', 'successful reconciled stage', ?, ?)""",
                (run_id, step, json.dumps(evidence, sort_keys=True), json.dumps(evidence, sort_keys=True)),
            )
            connection.execute(
                """UPDATE orchestration_steps SET status='SUCCESS', completed_at=?, evidence=?
                   WHERE orchestration_run_id=? AND step_name=? AND status='RUNNING'""",
                (_now(), json.dumps(evidence, sort_keys=True), run_id, step),
            )
            connection.commit()
        except Exception as error:
            _analytical_failure(connection, run_id, step, native_id, error)
            raise


def create_database(
    database: str | Path, run_id: str, monitoring_cutoff_utc: str, *,
    stage2a_path: str | Path, stage3_path: str | Path, seeds_path: str | Path,
    migration_directory: str | Path = ROOT / "sql" / "sqlite",
    through_stage5d: bool = False, configuration_directory: str | Path = ROOT / "config",
) -> None:
    """Exclusively create a database and commit migration and input evidence.

    Run IDs are unique within each database. A retry requires a new path and ID;
    cross-database ID uniqueness is caller governance, not a registry.
    """
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("A non-empty orchestration run ID is required")
    cutoff = _cutoff(monitoring_cutoff_utc)
    path = Path(database)
    with path.open("xb"):
        pass
    try:
        migrations = _migrations(Path(migration_directory))
        connection = sqlite3.connect(path)
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
                raise OrchestrationError("Could not enable foreign-key enforcement")
            started = _now()
            for migration in migrations:
                try:
                    connection.executescript(migration["text"])
                except sqlite3.Error as error:
                    migration["status"] = "FAILED"
                    migration["diagnostic"] = f"{type(error).__name__}: {error}"
                    error.add_note(f"Migration {migration['filename']} failed; orchestration evidence was not persisted.")
                    raise
                migration["status"] = "SUCCESS"
            connection.execute("BEGIN")
            _initialise(connection, run_id, cutoff, migrations, started)
            connection.commit()
            connection.execute("BEGIN")
            try:
                results = populate_generated_inputs(
                    connection, run_id, stage2a_path=stage2a_path, stage3_path=stage3_path,
                    seeds_path=seeds_path, stage2a_step="STAGE_2A_INPUTS", stage3_step="STAGE_3_INPUTS",
                    stage2a_order=ORDERS["STAGE_2A_INPUTS"], stage3_order=ORDERS["STAGE_3_INPUTS"],
                )
                _verify_population(connection, run_id, results)
                connection.commit()
            except Exception as error:
                _record_failure(connection, run_id, error)
                raise
            if through_stage5d:
                directory = Path(configuration_directory)
                paths = {
                    "stage2a": Path(stage2a_path), "stage3": Path(stage3_path), "seeds": Path(seeds_path),
                    **{name: directory / f"{name}.toml" for name in
                       ("stage4", "stage4_2", "stage5", "stage5b", "stage5c", "stage5d")},
                }
                _run_through_5d(connection, run_id, paths)
        finally:
            connection.close()
    except Exception as error:
        error.add_note(f"Incomplete database retained at {path}; it is unusable and must not be retried in place.")
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("database", "run-id", "monitoring-cutoff-utc", "stage2a-config", "stage3-config", "seed-config"):
        parser.add_argument(f"--{argument}", required=True)
    parser.add_argument("--migration-directory", default=str(ROOT / "sql" / "sqlite"))
    parser.add_argument("--through-stage5d", action="store_true")
    parser.add_argument("--configuration-directory", default=str(ROOT / "config"))
    args = parser.parse_args(argv)
    try:
        create_database(
            args.database, args.run_id, args.monitoring_cutoff_utc,
            stage2a_path=args.stage2a_config, stage3_path=args.stage3_config,
            seeds_path=args.seed_config, migration_directory=args.migration_directory,
            through_stage5d=args.through_stage5d, configuration_directory=args.configuration_directory,
        )
    except (OSError, ValueError, sqlite3.Error, OrchestrationError, InputInfrastructureError) as error:
        print(f"Orchestration failed: {type(error).__name__}: {error}", file=sys.stderr)
        for note in getattr(error, "__notes__", ()):
            print(note, file=sys.stderr)
        return 1
    phase = "Step 4 through Stage 5D" if args.through_stage5d else "Step 3"
    print(f"Stage 6 {phase} complete: {args.database}; orchestration remains RUNNING.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
