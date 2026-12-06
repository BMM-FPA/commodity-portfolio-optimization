"""Create a fresh synthetic database through Stage 3; later stages remain pending."""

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
from typing import Any

from commodity_analytics.orchestration_inputs import (
    DATASETS, MARKET_RULE_IDENTITY, InputInfrastructureError, _fingerprint, populate_generated_inputs,
)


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


def create_database(
    database: str | Path, run_id: str, monitoring_cutoff_utc: str, *,
    stage2a_path: str | Path, stage3_path: str | Path, seeds_path: str | Path,
    migration_directory: str | Path = ROOT / "sql" / "sqlite",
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
    args = parser.parse_args(argv)
    try:
        create_database(
            args.database, args.run_id, args.monitoring_cutoff_utc,
            stage2a_path=args.stage2a_config, stage3_path=args.stage3_config,
            seeds_path=args.seed_config, migration_directory=args.migration_directory,
        )
    except (OSError, ValueError, sqlite3.Error, OrchestrationError, InputInfrastructureError) as error:
        print(f"Orchestration failed: {type(error).__name__}: {error}", file=sys.stderr)
        for note in getattr(error, "__notes__", ()):
            print(note, file=sys.stderr)
        return 1
    print(f"Stage 6 Step 3 complete: {args.database}; orchestration remains RUNNING.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
