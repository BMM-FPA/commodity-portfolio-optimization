"""Persist governed synthetic inputs in an existing caller-owned transaction."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import tomllib
from typing import Iterable, Mapping, Sequence

from commodity_analytics.calendar import generate_calendar, generate_delivery_months
from commodity_analytics.config import load_stage2a_config
from commodity_analytics.generate_contracts import GENERATOR_VERSION as CONTRACT_VERSION
from commodity_analytics.generate_contracts import generate_contracts
from commodity_analytics.generate_curves import GENERATOR_VERSION as CURVE_VERSION
from commodity_analytics.generate_curves import generate_curves
from commodity_analytics.generate_fx import GENERATOR_VERSION as FX_VERSION
from commodity_analytics.generate_fx import generate_fx
from commodity_analytics.generate_spot import GENERATOR_VERSION as SPOT_VERSION
from commodity_analytics.generate_spot import generate_spot
from commodity_analytics.stage3_config import load_stage3_config
from commodity_analytics.stage3_rules import EXPECTED_MARKETS


ROOT = Path(__file__).resolve().parents[2]
MARKET_RULE_IDENTITY = "commodity_analytics.stage3_rules.EXPECTED_MARKETS"
SYNTHETIC_MARKET_INDICATOR = 1

# Explicit projections are also the fingerprint field order.
DATASETS = {
    "calendar": ("calendar_date year month day day_of_week is_weekday is_business_day calendar_version", "calendar_date"),
    "delivery_months": ("delivery_month delivery_year delivery_month_number delivery_start_date delivery_end_date calendar_days", "delivery_month"),
    "markets": ("market_id commodity market_name price_currency price_unit is_synthetic", "market_id"),
    "fx_rates": ("fx_date currency_pair quote_convention rate_chf_per_eur rate_type generator_version seed_id", "fx_date"),
    "spot_prices": ("price_date market_id spot_price_eur_mwh settlement_price_eur_mwh price_status generator_version seed_id", "price_date market_id"),
    "forward_curves": ("valuation_date market_id delivery_month forward_price_eur_mwh curve_rank curve_method generator_version seed_id", "valuation_date market_id delivery_month"),
    "hedge_relationships": ("hedge_relationship_id portfolio_id relationship_type description", "hedge_relationship_id"),
    "contracts": ("contract_id portfolio_id book_id strategy contract_type contract_status delivery_status direction market_id counterparty_id trade_date delivery_start_month delivery_end_month nominal_period_quantity_mwh quantity_unit price_currency price_unit reporting_currency maturity_bucket risk_inclusion_flag valuation_inclusion_flag hedge_designation hedge_relationship_id termination_date", "contract_id"),
    "fixed_forward_terms": ("contract_id fixed_price_eur_mwh", "contract_id"),
    "floating_price_terms": ("contract_id reference_market_id reset_frequency spread_eur_mwh", "contract_id"),
    "commodity_swap_terms": ("contract_id fixed_price_eur_mwh floating_market_id payment_frequency", "contract_id"),
    "option_terms": ("contract_id option_right exercise_style strike_eur_mwh expiry_date settlement_style synthetic_premium_eur_mwh", "contract_id"),
    "shaped_contract_terms": ("contract_id profile_code", "contract_id"),
    "volume_flexible_terms": ("contract_id minimum_quantity_mwh maximum_quantity_mwh nomination_frequency nomination_notice_days swing_limit_mwh", "contract_id"),
    "take_or_pay_terms": ("contract_id minimum_take_quantity_mwh take_or_pay_fraction shortfall_price_eur_mwh make_up_allowed make_up_period_months", "contract_id"),
    "location_basis_terms": ("contract_id source_market_id target_market_id basis_spread_eur_mwh", "contract_id"),
    "contract_delivery_periods": ("contract_id delivery_month quantity_mwh period_status", "contract_id delivery_month"),
    "contract_settlement_periods": ("contract_id delivery_month settlement_due_date settlement_status", "contract_id delivery_month"),
    "contract_delivery_shape_weights": ("contract_id delivery_month profile_block volume_weight", "contract_id delivery_month profile_block"),
}
TERMS = {
    "FIXED_PRICE_FORWARD": "fixed_forward_terms",
    "FLOATING_PRICE": "floating_price_terms",
    "COMMODITY_SWAP": "commodity_swap_terms",
    "EUROPEAN_CALL": "option_terms",
    "EUROPEAN_PUT": "option_terms",
    "SHAPED": "shaped_contract_terms",
    "VOLUME_FLEXIBLE": "volume_flexible_terms",
    "TAKE_OR_PAY": "take_or_pay_terms",
    "LOCATION_BASIS": "location_basis_terms",
}
REFERENCES = {
    "portfolios": ("portfolio_id portfolio_name reporting_currency", "portfolio_id"),
    "books": ("book_id portfolio_id book_name expected_contract_count", "book_id"),
    "counterparties": ("counterparty_id counterparty_name counterparty_category is_synthetic", "counterparty_id"),
    "contract_dimension_targets": ("dimension_name dimension_value expected_count", "dimension_name dimension_value"),
}
EVIDENCE_OBJECTS = {
    "orchestration_runs", "orchestration_steps", "orchestration_step_dependencies",
    "orchestration_inputs", "orchestration_controls",
}
TARGET_OBJECTS = set(DATASETS) | set(REFERENCES) | {"contract_control_exceptions", "stage3_reconciliation"}


class InputInfrastructureError(RuntimeError):
    """The prepared connection or schema cannot support this adapter."""


class InputPopulationError(ValueError):
    """A synthetic input generation or reconciliation control failed."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _canonical(value: object) -> object:
    if isinstance(value, float):
        if not math.isfinite(value):
            raise InputPopulationError("Non-finite floating-point input")
        return {"float64_hex": value.hex()}
    if value is None or isinstance(value, (str, int)):
        return value
    raise InputPopulationError(f"Unsupported fingerprint value type: {type(value).__name__}")


def _fingerprint(rows: Iterable[Sequence[object]]) -> tuple[int, str]:
    digest = hashlib.sha256()
    count = 0
    for row in rows:
        encoded = json.dumps([_canonical(value) for value in row], ensure_ascii=True, separators=(",", ":"))
        digest.update(encoded.encode("ascii") + b"\n")
        count += 1
    return count, digest.hexdigest()


def _normalise_ddl(sql: str) -> str:
    sql = re.sub(r"\bIF\s+NOT\s+EXISTS\s+", "", sql, count=1, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", sql.strip().rstrip(";")).strip()


def _migration_objects(path: Path) -> dict[str, tuple[str, str, str]]:
    objects: dict[str, tuple[str, str, str]] = {}
    statement = ""
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        statement += line
        if not sqlite3.complete_statement(statement):
            continue
        match = re.match(
            r"\s*CREATE\s+(?:UNIQUE\s+)?(TABLE|INDEX|TRIGGER|VIEW)\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)",
            statement, re.IGNORECASE,
        )
        if match:
            kind, name = match.groups()
            objects[name] = (kind.lower(), name, _normalise_ddl(statement))
        statement = ""
    return objects


def _verify_schema(connection: sqlite3.Connection, objects: Mapping[str, tuple[str, str, str]],
                   names: set[str], label: str) -> None:
    for name in sorted(names):
        expected = objects.get(name)
        if expected is None:
            raise InputInfrastructureError(f"{label}: expected schema definition missing for {name}")
        row = connection.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE name = ?", (name,)
        ).fetchone()
        if row is None or row[2] is None or (row[0], row[1], _normalise_ddl(row[2])) != expected:
            raise InputInfrastructureError(f"{label}: missing or incompatible schema object {name}")
        if connection.execute("SELECT 1 FROM sqlite_temp_master WHERE name=?", (name,)).fetchone():
            raise InputInfrastructureError(f"{label}: temporary object shadows {name}")
    tables = {name for name in names if objects[name][0] == "table"}
    expected_triggers = {name for name in names if objects[name][0] == "trigger"}
    for catalogue in ("sqlite_master", "sqlite_temp_master"):
        for trigger, table in connection.execute(f"SELECT name, tbl_name FROM {catalogue} WHERE type='trigger'"):
            if table in tables and (catalogue != "sqlite_master" or trigger not in expected_triggers):
                raise InputInfrastructureError(f"{label}: unexpected trigger {trigger} on {table}")


def _schema_definitions(filename: str) -> dict[str, tuple[str, str, str]]:
    try:
        return _migration_objects(ROOT / "sql" / "sqlite" / filename)
    except OSError as error:
        raise InputInfrastructureError(f"Cannot read approved schema {filename}: {error}") from error


def _record_input(connection: sqlite3.Connection, run_id: str, name: str, kind: str,
                  scope: str, count: int, digest: str, snapshot: str | None,
                  reference: str) -> None:
    connection.execute(
        """INSERT INTO orchestration_inputs
        (orchestration_run_id, input_name, input_kind, selection_scope, presence_status,
         record_count, content_fingerprint, snapshot, source_reference, status_reason)
        VALUES (?, ?, ?, ?, 'PRESENT', ?, ?, ?, ?, NULL)""",
        (run_id, name, kind, scope, count, digest, snapshot, reference),
    )


def _control(connection: sqlite3.Connection, run_id: str, step: str, name: str,
             expected: object, observed: object, evidence: str) -> None:
    connection.execute(
        """INSERT INTO orchestration_controls
        (orchestration_run_id, step_name, control_name, status, expected_value, observed_value, evidence)
        VALUES (?, ?, ?, 'PASS', ?, ?, ?)""",
        (run_id, step, name, str(expected), str(observed), evidence),
    )


def _dataset(connection: sqlite3.Connection, run_id: str, step: str, table: str,
             rows: Sequence[Mapping[str, object]], expected: int, reference: str) -> dict[str, object]:
    columns, ordering = DATASETS[table]
    fields = columns.split()
    keys = ordering.split()
    if len(rows) != expected:
        raise InputPopulationError(f"{table}: expected {expected} rows, generated {len(rows)}")
    extra_fields = {
        "contracts": {"type_terms"},
        "contract_delivery_periods": {"delivery_start_date", "delivery_end_date"},
    }.get(table, set())
    for row in rows:
        if set(row) != set(fields) | extra_fields:
            raise InputPopulationError(f"{table}: generated columns do not match the explicit mapping")
    try:
        projected = [tuple(row[field] for field in fields) for row in rows]
    except KeyError as error:
        raise InputPopulationError(f"{table}: missing generated column {error.args[0]}") from error
    positions = [fields.index(key) for key in keys]
    projected.sort(key=lambda row: tuple(row[index] for index in positions))
    generated_count, generated_hash = _fingerprint(projected)
    placeholders = ", ".join("?" for _ in fields)
    connection.executemany(f"INSERT INTO {table} ({', '.join(fields)}) VALUES ({placeholders})", projected)
    persisted_count, persisted_hash = _fingerprint(
        connection.execute(f"SELECT {', '.join(fields)} FROM {table} ORDER BY {', '.join(keys)}")
    )
    if persisted_count != generated_count or persisted_hash != generated_hash:
        raise InputPopulationError(
            f"{table}: generated and persisted counts or fingerprints differ "
            f"({generated_count}, {generated_hash}) != ({persisted_count}, {persisted_hash})"
        )
    _record_input(connection, run_id, table, "GENERATED", f"columns={columns}; order={ordering}",
                  persisted_count, persisted_hash, None, reference)
    _control(connection, run_id, step, f"{table}:expected_count", expected, generated_count, "Configured or derived count reconciled")
    _control(connection, run_id, step, f"{table}:persisted_count", generated_count, persisted_count, "Generated and persisted counts reconciled")
    _control(connection, run_id, step, f"{table}:fingerprint", generated_hash, persisted_hash, "Ordered generated and persisted fingerprints reconciled")
    return {"configured_or_expected": expected, "generated": generated_count,
            "persisted": persisted_count, "fingerprint": persisted_hash}


def _snapshot_file(connection: sqlite3.Connection, run_id: str, name: str, path: Path) -> bytes:
    try:
        content = path.read_bytes()
    except FileNotFoundError as error:
        connection.execute(
            """INSERT INTO orchestration_inputs
            (orchestration_run_id, input_name, input_kind, selection_scope, presence_status,
             source_reference, status_reason) VALUES (?, ?, 'CONFIGURATION', 'complete UTF-8 file',
             'MISSING', ?, ?)""",
            (run_id, name, str(path), str(error)),
        )
        raise
    text = content.decode("utf-8")
    _record_input(connection, run_id, name, "CONFIGURATION", "complete UTF-8 file", 1,
                  hashlib.sha256(content).hexdigest(), text, str(path))
    return content


def _market_rows(document: Mapping[str, object], currency: str, unit: str) -> list[dict[str, object]]:
    records = document["markets"]
    if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
        raise InputPopulationError("Stage 3 markets must be an array of complete definitions")
    configured = {}
    for market in records:
        try:
            market_id = market["market_id"]
            values = (market["market_name"], market["commodity"], market["expected_contract_count"])
        except KeyError as error:
            raise InputPopulationError(f"Market definition missing {error.args[0]}") from error
        if not isinstance(market_id, str) or not market_id or market_id in configured:
            raise InputPopulationError("Market identifiers must be present and unique")
        configured[market_id] = values
    if configured != EXPECTED_MARKETS:
        raise InputPopulationError("Configured markets disagree with governed Stage 3 market rules")
    return [
        {"market_id": market_id, "market_name": values[0], "commodity": values[1],
         "price_currency": currency, "price_unit": unit,
         "is_synthetic": SYNTHETIC_MARKET_INDICATOR}
        for market_id, values in sorted(configured.items())
    ]


def _reference_evidence(connection: sqlite3.Connection, run_id: str, document: Mapping[str, object], step: str) -> None:
    portfolio = document["portfolio"]
    expected_portfolios = [(portfolio["portfolio_id"], portfolio["portfolio_name"], portfolio["reporting_currency"])]
    actual_portfolios = [tuple(row) for row in connection.execute(
        "SELECT portfolio_id, portfolio_name, reporting_currency FROM portfolios ORDER BY portfolio_id"
    )]
    expected_books = sorted(
        (book["book_id"], portfolio["portfolio_id"], book["book_name"], book["expected_contract_count"])
        for book in document["books"]
    )
    actual_books = [tuple(row) for row in connection.execute(
        "SELECT book_id, portfolio_id, book_name, expected_contract_count FROM books ORDER BY book_id"
    )]
    if actual_portfolios != expected_portfolios or actual_books != expected_books:
        raise InputPopulationError("Stage 3 schema reference portfolio or books differ from configuration")
    _control(connection, run_id, step, "reference:portfolios", len(expected_portfolios),
             len(actual_portfolios), "Schema-seeded portfolio matches configuration")
    _control(connection, run_id, step, "reference:books", len(expected_books),
             len(actual_books), "Schema-seeded books match configuration")
    for table, (columns, ordering) in REFERENCES.items():
        count, digest = _fingerprint(connection.execute(
            f"SELECT {', '.join(columns.split())} FROM {table} ORDER BY {', '.join(ordering.split())}"
        ))
        _record_input(connection, run_id, table, "SCHEMA_REFERENCE", f"columns={columns}; order={ordering}",
                      count, digest, None, "sql/sqlite/003_stage3_schema.sql")


def _reconcile_allocations(connection: sqlite3.Connection, run_id: str, config: object, step: str) -> None:
    dimensions = (
        ("CONTRACT_TYPE", "SELECT contract_type, COUNT(*) FROM contracts GROUP BY contract_type", config.contract_allocation),
        ("CONTRACT_STATUS", "SELECT contract_status, COUNT(*) FROM contracts GROUP BY contract_status", config.contract_status_counts),
        ("DELIVERY_STATUS", "SELECT delivery_status, COUNT(*) FROM contracts GROUP BY delivery_status", config.delivery_status_counts),
        ("OPEN_DELIVERY_STATUS", "SELECT delivery_status, COUNT(*) FROM contracts WHERE contract_status='OPEN' GROUP BY delivery_status", config.open_delivery_status_counts),
        ("OPEN_MATURITY_BUCKET", "SELECT maturity_bucket, COUNT(*) FROM contracts WHERE contract_status='OPEN' GROUP BY maturity_bucket", config.open_maturity_bucket_counts),
        ("BOOK", "SELECT book_id, COUNT(*) FROM contracts GROUP BY book_id", config.book_counts),
        ("MARKET", "SELECT market_id, COUNT(*) FROM contracts GROUP BY market_id", config.market_counts),
        ("COMMODITY", "SELECT markets.commodity, COUNT(*) FROM contracts JOIN markets USING (market_id) GROUP BY markets.commodity", config.commodity_counts),
        ("DIRECTION", "SELECT direction, COUNT(*) FROM contracts GROUP BY direction", config.direction_counts),
        ("COUNTERPARTY_CATEGORY", "SELECT counterparty_category, COUNT(*) FROM counterparties GROUP BY counterparty_category", config.counterparty_category_counts),
    )
    for name, query, expected in dimensions:
        observed = dict(connection.execute(query))
        if observed != dict(expected):
            raise InputPopulationError(f"Stage 3 {name} allocation mismatch: expected {dict(expected)}, observed {observed}")
        _control(connection, run_id, step, f"allocation:{name}", dict(expected), observed, "Allocation reconciled")
    rows = connection.execute(
        "SELECT dimension_name, dimension_value, expected_count, actual_count, is_reconciled FROM stage3_reconciliation"
    ).fetchall()
    targets = sum(len(expected) for _, _, expected in dimensions) + 2
    if len(rows) != targets or any(row[4] != 1 for row in rows):
        raise InputPopulationError(f"Stage 3 native reconciliation failed: {rows}")
    _control(connection, run_id, step, "stage3_reconciliation", targets, len(rows), "All native dimensions reconciled")


def populate_generated_inputs(
    connection: sqlite3.Connection, run_id: str, *,
    stage2a_path: str | Path, stage3_path: str | Path, seeds_path: str | Path,
    stage2a_step: str = "2A", stage3_step: str = "3",
    stage2a_order: int = 1, stage3_order: int = 2,
) -> dict[str, dict[str, object]]:
    """Populate both stages atomically inside an already active caller-owned transaction.

    The caller commits or rolls back both data and evidence. On a controlled failure
    generated data and successful controls are rolled back to a savepoint, and
    failure evidence remains uncommitted in the caller's transaction.
    """
    if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise InputInfrastructureError("Foreign-key enforcement must be enabled")
    if not connection.in_transaction:
        raise InputInfrastructureError("An active caller-owned transaction is required")
    if (not isinstance(stage2a_step, str) or not stage2a_step.strip()
            or not isinstance(stage3_step, str) or not stage3_step.strip()
            or stage2a_step == stage3_step
            or type(stage2a_order) is not int or type(stage3_order) is not int
            or stage2a_order < 1 or stage2a_order >= stage3_order):
        raise InputInfrastructureError("Input steps require distinct names and increasing positive integer orders")
    evidence = _schema_definitions("017_orchestration.sql")
    _verify_schema(connection, evidence, set(evidence), "Orchestration evidence infrastructure")
    run = connection.execute("SELECT status FROM orchestration_runs WHERE orchestration_run_id=?", (run_id,)).fetchone()
    if run is None or run[0] != "RUNNING":
        raise InputInfrastructureError("An existing RUNNING orchestration run is required")
    steps = connection.execute(
        "SELECT step_name, step_order, status FROM orchestration_steps WHERE orchestration_run_id=? AND step_name IN (?, ?)",
        (run_id, stage2a_step, stage3_step),
    ).fetchall()
    if any(row[2] != "PENDING" for row in steps):
        raise InputInfrastructureError("Stage 2A or Stage 3 population already exists for this run")
    connection.execute("SAVEPOINT stage6_input_setup")
    try:
        existing = {row[0]: row[1] for row in steps}
        for name, order in ((stage2a_step, stage2a_order), (stage3_step, stage3_order)):
            if name in existing and existing[name] != order:
                raise InputInfrastructureError(f"Existing input step {name} has unexpected order {existing[name]}")
            if name not in existing:
                connection.execute(
                    "INSERT INTO orchestration_steps (orchestration_run_id, step_name, step_order, status) VALUES (?, ?, ?, 'PENDING')",
                    (run_id, name, order),
                )
        dependency = connection.execute(
            "SELECT 1 FROM orchestration_step_dependencies WHERE orchestration_run_id=? AND step_name=? AND depends_on_step_name=?",
            (run_id, stage3_step, stage2a_step),
        ).fetchone()
        if dependency is None:
            connection.execute("INSERT INTO orchestration_step_dependencies VALUES (?, ?, ?)", (run_id, stage3_step, stage2a_step))
        connection.execute("RELEASE SAVEPOINT stage6_input_setup")
    except (sqlite3.IntegrityError, InputInfrastructureError) as error:
        connection.execute("ROLLBACK TO SAVEPOINT stage6_input_setup")
        connection.execute("RELEASE SAVEPOINT stage6_input_setup")
        raise InputInfrastructureError(f"Cannot initialize Stage 2A and Stage 3 evidence: {error}") from error
    active = stage2a_step
    started = _now()
    stage2_started = started
    existing_inputs = {row[0] for row in connection.execute(
        "SELECT input_name FROM orchestration_inputs WHERE orchestration_run_id=?", (run_id,)
    )}
    connection.execute("SAVEPOINT stage6_generated_inputs")
    try:
        target = _schema_definitions("001_schema.sql")
        target.update(_schema_definitions("003_stage3_schema.sql"))
        target_names = TARGET_OBJECTS | {
            name for name, (kind, _, _) in target.items() if kind == "trigger"
        }
        _verify_schema(connection, target, target_names, "Synthetic input infrastructure")
        for table in DATASETS:
            if connection.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None:
                raise InputPopulationError(f"Target table {table} is not empty")
        if connection.execute("SELECT 1 FROM contract_control_exceptions LIMIT 1").fetchone():
            raise InputPopulationError("Target table contract_control_exceptions is not empty")
        paths = {"stage2a_config": Path(stage2a_path), "stage3_config": Path(stage3_path), "seed_config": Path(seeds_path)}
        snapshots = {name: _snapshot_file(connection, run_id, name, path) for name, path in paths.items()}
        stage3_document = tomllib.loads(snapshots["stage3_config"].decode("utf-8"))
        seed_document = tomllib.loads(snapshots["seed_config"].decode("utf-8"))
        stage2 = load_stage2a_config(paths["stage2a_config"], paths["seed_config"])
        stage3 = load_stage3_config(paths["stage3_config"], paths["seed_config"])
        if any(path.read_bytes() != snapshots[name] for name, path in paths.items()):
            raise InputPopulationError("Configuration changed while it was being loaded")
        seed_values = {
            "calendar_seed": seed_document["seeds"]["calendar_seed"], "fx_seed": stage2.fx_seed,
            "spot_seed": stage2.spot_seed, "forward_curve_seed": stage2.forward_curve_seed,
            **stage3.seeds,
        }
        for name, value in seed_values.items():
            if seed_document["seeds"][name] != value:
                raise InputPopulationError(f"Seed {name} differs from the configuration used")
            snapshot = json.dumps({"name": name, "value": value}, sort_keys=True, separators=(",", ":"))
            _record_input(connection, run_id, name, "SEED", "individual configured seed", 1,
                          hashlib.sha256(snapshot.encode("utf-8")).hexdigest(), snapshot, str(paths["seed_config"]))
        results: dict[str, dict[str, object]] = {}
        markets = _market_rows(stage3_document, stage2.commodity_price_currency, stage2.commodity_price_unit)
        stage2_sets = (
            ("calendar", generate_calendar(stage2), stage2.expected_calendar_dates, "commodity_analytics.calendar.generate_calendar"),
            ("delivery_months", generate_delivery_months(stage2), stage2.expected_delivery_months, "commodity_analytics.calendar.generate_delivery_months"),
            ("markets", markets, stage2.expected_markets,
             f"{paths['stage3_config']}; {MARKET_RULE_IDENTITY}; Stage 6 governance: is_synthetic=1"),
            ("fx_rates", generate_fx(stage2), stage2.expected_fx_observations, f"commodity_analytics.generate_fx:{FX_VERSION}; seed=fx_seed"),
            ("spot_prices", generate_spot(stage2), stage2.expected_spot_settlement_records, f"commodity_analytics.generate_spot:{SPOT_VERSION}; seed=spot_seed"),
            ("forward_curves", generate_curves(stage2), stage2.expected_forward_curve_records, f"commodity_analytics.generate_curves:{CURVE_VERSION}; seed=forward_curve_seed"),
        )
        connection.execute("UPDATE orchestration_steps SET status='RUNNING', started_at=? WHERE orchestration_run_id=? AND step_name=?", (started, run_id, stage2a_step))
        for table, rows, expected, reference in stage2_sets:
            results[table] = _dataset(connection, run_id, active, table, rows, expected, reference)
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise InputPopulationError(f"Stage 2A foreign-key violations: {violations[:5]}")
        _control(connection, run_id, active, "foreign_keys", 0, len(violations), "No foreign-key violations")
        connection.execute("UPDATE orchestration_steps SET status='SUCCESS', completed_at=? WHERE orchestration_run_id=? AND step_name=?", (_now(), run_id, stage2a_step))
        active = stage3_step
        started = _now()
        connection.execute("UPDATE orchestration_steps SET status='RUNNING', started_at=? WHERE orchestration_run_id=? AND step_name=?", (started, run_id, stage3_step))
        generated = generate_contracts(stage3)
        if stage3.expected_contract_count != 1000:
            raise InputPopulationError("Stage 3 requires exactly 1,000 contracts")
        _reference_evidence(connection, run_id, stage3_document, stage3_step)
        term_rows: dict[str, list[Mapping[str, object]]] = {name: [] for name in dict.fromkeys(TERMS.values())}
        for contract in generated.contracts:
            try:
                table = TERMS[contract["contract_type"]]
            except KeyError as error:
                raise InputPopulationError(f"Unsupported generated contract type: {contract['contract_type']}") from error
            if contract["type_terms"].get("contract_id") != contract["contract_id"]:
                raise InputPopulationError(f"Terms do not match contract {contract['contract_id']}")
            term_rows[table].append(contract["type_terms"])
        dimensions = {row[0]: (row[1], row[2]) for row in connection.execute(
            "SELECT delivery_month, delivery_start_date, delivery_end_date FROM delivery_months"
        )}
        for period in generated.delivery_periods:
            if dimensions.get(period["delivery_month"]) != (period["delivery_start_date"], period["delivery_end_date"]):
                raise InputPopulationError(f"Delivery dimension mismatch for {period['delivery_month']}")
        shaped_contracts = {contract["contract_id"] for contract in generated.contracts if contract["contract_type"] == "SHAPED"}
        expected_weights = 3 * sum(period["contract_id"] in shaped_contracts for period in generated.delivery_periods)
        source = f"commodity_analytics.generate_contracts:{CONTRACT_VERSION}; seeds=contract_seed,schedule_seed,counterparty_seed"
        stage3_sets: list[tuple[str, Sequence[Mapping[str, object]], int]] = [
            ("hedge_relationships", generated.hedge_relationships, len(generated.hedge_relationships)),
            ("contracts", generated.contracts, stage3.expected_contract_count),
        ]
        for table, rows in term_rows.items():
            expected = sum(stage3.contract_allocation[kind] for kind, mapped in TERMS.items() if mapped == table)
            stage3_sets.append((table, rows, expected))
        stage3_sets.extend([
            ("contract_delivery_periods", generated.delivery_periods, len(generated.delivery_periods)),
            ("contract_settlement_periods", generated.settlement_periods, len(generated.delivery_periods)),
            ("contract_delivery_shape_weights", generated.shape_weights, expected_weights),
        ])
        for table, rows, expected in stage3_sets:
            results[table] = _dataset(connection, run_id, active, table, rows, expected, source)
        _reconcile_allocations(connection, run_id, stage3, stage3_step)
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise InputPopulationError(f"Stage 3 foreign-key violations: {violations[:5]}")
        _control(connection, run_id, active, "foreign_keys", 0, len(violations), "No foreign-key violations")
        if any(path.read_bytes() != snapshots[name] for name, path in paths.items()):
            raise InputPopulationError("Configuration changed during input population")
        connection.execute("UPDATE orchestration_steps SET status='SUCCESS', completed_at=? WHERE orchestration_run_id=? AND step_name=?", (_now(), run_id, stage3_step))
        connection.execute("RELEASE SAVEPOINT stage6_generated_inputs")
        return results
    except Exception as error:
        if not connection.in_transaction:
            raise InputInfrastructureError(
                f"Population failed and the caller transaction is unavailable; failure evidence was not retained: {error}"
            ) from error
        retained_inputs = [row for row in connection.execute(
            """SELECT orchestration_run_id, input_name, input_kind, selection_scope, presence_status,
                      record_count, content_fingerprint, snapshot, source_reference, status_reason
               FROM orchestration_inputs WHERE orchestration_run_id=? AND input_kind IN ('CONFIGURATION', 'SEED')""",
            (run_id,),
        ) if row[1] not in existing_inputs]
        connection.execute("ROLLBACK TO SAVEPOINT stage6_generated_inputs")
        connection.execute("RELEASE SAVEPOINT stage6_generated_inputs")
        diagnostic = f"{type(error).__name__}: {error}"
        completed = _now()
        try:
            connection.execute(
                """UPDATE orchestration_steps SET status='FAILED', started_at=?, completed_at=?, failure_diagnostic=?
                   WHERE orchestration_run_id=? AND step_name=?""",
                (started, completed, diagnostic, run_id, active),
            )
            if active == stage2a_step:
                connection.execute(
                    """UPDATE orchestration_steps SET status='BLOCKED', completed_at=?, failure_diagnostic=?
                       WHERE orchestration_run_id=? AND step_name=?""",
                    (completed, f"Stage 2A failed: {diagnostic}", run_id, stage3_step),
                )
            else:
                connection.execute(
                    """UPDATE orchestration_steps SET status='FAILED', started_at=?, completed_at=?, failure_diagnostic=?
                       WHERE orchestration_run_id=? AND step_name=?""",
                    (stage2_started, completed, f"Stage 2A population rolled back after Stage 3 failed: {diagnostic}", run_id, stage2a_step),
                )
            connection.executemany(
                "INSERT INTO orchestration_inputs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", retained_inputs,
            )
            connection.execute(
                """INSERT INTO orchestration_controls
                (orchestration_run_id, step_name, control_name, status, expected_value, observed_value, evidence)
                VALUES (?, ?, 'population', 'FAIL', 'complete atomic population', ?, ?)""",
                (run_id, active, diagnostic, diagnostic),
            )
        except sqlite3.Error as evidence_error:
            raise InputInfrastructureError(
                f"Population failed ({diagnostic}); failure evidence could not be retained: {evidence_error}"
            ) from evidence_error
        raise
