import hashlib
import json
import shutil
import sqlite3
import tomllib
from pathlib import Path

import pytest

from commodity_analytics import orchestration_inputs as adapter
from commodity_analytics.calendar import generate_calendar, generate_delivery_months
from commodity_analytics.config import load_stage2a_config
from commodity_analytics.generate_contracts import generate_contracts
from commodity_analytics.generate_curves import generate_curves
from commodity_analytics.generate_fx import generate_fx
from commodity_analytics.generate_spot import generate_spot
from commodity_analytics.stage3_config import load_stage3_config
from commodity_analytics.stage3_rules import EXPECTED_MARKETS
from commodity_analytics.storage import apply_schema


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config"
STAGE2 = CONFIG / "stage2a.toml"
STAGE3 = CONFIG / "stage3.toml"
SEEDS = CONFIG / "seeds.toml"
PATHS = {"stage2a_path": STAGE2, "stage3_path": STAGE3, "seeds_path": SEEDS}


@pytest.fixture(scope="module")
def prepared_database(tmp_path_factory):
    database = tmp_path_factory.mktemp("stage6-input-baseline") / "prepared.sqlite"
    migrations = sorted((ROOT / "sql" / "sqlite").glob("0*.sql"))
    assert [int(path.name[:3]) for path in migrations] == list(range(1, 18))
    apply_schema(database, migrations)
    return database


@pytest.fixture
def db(prepared_database, tmp_path):
    path = tmp_path / "input.sqlite"
    shutil.copyfile(prepared_database, path)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute(
        "INSERT INTO orchestration_runs VALUES ('run', 'RUNNING', '2026-01-01T00:00:00Z', "
        "'2026-01-01T00:00:00Z', NULL, '{}', NULL, NULL)"
    )
    yield connection
    connection.close()


@pytest.fixture(scope="module")
def populated(prepared_database, tmp_path_factory):
    path = tmp_path_factory.mktemp("stage6-populated") / "populated.sqlite"
    shutil.copyfile(prepared_database, path)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute(
        "INSERT INTO orchestration_runs VALUES ('run', 'RUNNING', '2026-01-01T00:00:00Z', "
        "'2026-01-01T00:00:00Z', NULL, '{}', NULL, NULL)"
    )
    results = adapter.populate_generated_inputs(connection, "run", **PATHS)
    yield connection, results
    connection.close()


def test_full_generated_population_counts_reconciliation_and_transactions(populated):
    connection, results = populated
    assert connection.in_transaction
    expected = {
        "calendar": 1096, "delivery_months": 59, "markets": 4, "fx_rates": 783,
        "spot_prices": 3132, "forward_curves": 75168, "contracts": 1000,
        "contract_delivery_periods": 7156, "contract_settlement_periods": 7156,
        "contract_delivery_shape_weights": 2454, "hedge_relationships": 0,
        "fixed_forward_terms": 250, "floating_price_terms": 140,
        "commodity_swap_terms": 160, "option_terms": 160, "shaped_contract_terms": 100,
        "volume_flexible_terms": 70, "take_or_pay_terms": 70, "location_basis_terms": 50,
    }
    assert set(results) == set(expected)
    for table, count in expected.items():
        assert results[table]["configured_or_expected"] == count
        assert results[table]["generated"] == count
        assert results[table]["persisted"] == count
        assert connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == count
        assert connection.execute(
            "SELECT record_count, content_fingerprint FROM orchestration_inputs WHERE input_name=?", (table,)
        ).fetchone() == (count, results[table]["fingerprint"])
        assert connection.execute(
            "SELECT COUNT(*) FROM orchestration_controls WHERE control_name LIKE ? AND status='PASS'", (table + ":%",)
        ).fetchone()[0] == 3
    assert connection.execute(
        "SELECT step_name, status FROM orchestration_steps ORDER BY step_order"
    ).fetchall() == [("2A", "SUCCESS"), ("3", "SUCCESS")]
    assert connection.execute("SELECT step_name, depends_on_step_name FROM orchestration_step_dependencies").fetchall() == [("3", "2A")]
    assert connection.execute("SELECT COUNT(*) FROM stage3_reconciliation WHERE is_reconciled <> 1").fetchone() == (0,)
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert connection.execute("SELECT COUNT(*) FROM orchestration_controls WHERE status <> 'PASS'").fetchone() == (0,)


def test_governed_markets_and_provenance(populated):
    connection, results = populated
    config = load_stage2a_config(STAGE2, SEEDS)
    actual = connection.execute(
        "SELECT market_id, market_name, commodity, price_currency, price_unit, is_synthetic FROM markets ORDER BY market_id"
    ).fetchall()
    expected = [
        (market_id, name, commodity, config.commodity_price_currency, config.commodity_price_unit, 1)
        for market_id, (name, commodity, _) in sorted(EXPECTED_MARKETS.items())
    ]
    assert actual == expected
    assert results["markets"]["configured_or_expected"] == len(EXPECTED_MARKETS)
    provenance = connection.execute(
        "SELECT source_reference, content_fingerprint FROM orchestration_inputs WHERE input_name='markets'"
    ).fetchone()
    assert str(STAGE3) in provenance[0]
    assert adapter.MARKET_RULE_IDENTITY in provenance[0]
    assert "Stage 6 governance: is_synthetic=1" in provenance[0]
    assert provenance[1] == results["markets"]["fingerprint"]


def test_config_seed_and_generator_provenance(populated):
    connection, _ = populated
    for name, path in (("stage2a_config", STAGE2), ("stage3_config", STAGE3), ("seed_config", SEEDS)):
        record = connection.execute(
            "SELECT source_reference, snapshot, content_fingerprint FROM orchestration_inputs WHERE input_name=?", (name,)
        ).fetchone()
        assert record == (str(path), path.read_bytes().decode("utf-8"), hashlib.sha256(path.read_bytes()).hexdigest())
    seeds = tomllib.loads(SEEDS.read_text(encoding="utf-8"))["seeds"]
    for name, value in seeds.items():
        snapshot, source = connection.execute(
            "SELECT snapshot, source_reference FROM orchestration_inputs WHERE input_name=?", (name,)
        ).fetchone()
        assert json.loads(snapshot) == {"name": name, "value": value}
        assert source == str(SEEDS)
    for name, identity in (
        ("fx_rates", adapter.FX_VERSION), ("spot_prices", adapter.SPOT_VERSION),
        ("forward_curves", adapter.CURVE_VERSION), ("contracts", adapter.CONTRACT_VERSION),
    ):
        assert identity in connection.execute(
            "SELECT source_reference FROM orchestration_inputs WHERE input_name=?", (name,)
        ).fetchone()[0]


def test_lifecycle_and_generated_values_are_not_modified(populated):
    connection, _ = populated
    generated = generate_contracts(load_stage3_config(STAGE3, SEEDS))
    stage2 = load_stage2a_config(STAGE2, SEEDS)
    for table, rows in (
        ("calendar", generate_calendar(stage2)), ("delivery_months", generate_delivery_months(stage2)),
        ("fx_rates", generate_fx(stage2)), ("spot_prices", generate_spot(stage2)),
        ("forward_curves", generate_curves(stage2)), ("contracts", generated.contracts),
        ("contract_settlement_periods", generated.settlement_periods),
        ("contract_delivery_shape_weights", generated.shape_weights),
        ("hedge_relationships", generated.hedge_relationships),
    ):
        fields, ordering = adapter.DATASETS[table]
        columns = fields.split()
        positions = [columns.index(key) for key in ordering.split()]
        expected = sorted(
            (tuple(row[column] for column in columns) for row in rows),
            key=lambda row: tuple(row[index] for index in positions),
        )
        observed = connection.execute(
            f"SELECT {', '.join(columns)} FROM {table} ORDER BY {', '.join(ordering.split())}"
        ).fetchall()
        assert observed == expected
    for table in set(adapter.TERMS.values()):
        fields, ordering = adapter.DATASETS[table]
        columns = fields.split()
        expected = sorted(
            tuple(contract["type_terms"][column] for column in columns)
            for contract in generated.contracts if adapter.TERMS[contract["contract_type"]] == table
        )
        assert connection.execute(
            f"SELECT {', '.join(columns)} FROM {table} ORDER BY {', '.join(ordering.split())}"
        ).fetchall() == expected
    periods = sorted((row["contract_id"], row["delivery_month"], row["quantity_mwh"], row["period_status"])
                     for row in generated.delivery_periods)
    persisted = connection.execute(
        "SELECT contract_id, delivery_month, quantity_mwh, period_status FROM contract_delivery_periods ORDER BY contract_id, delivery_month"
    ).fetchall()
    assert persisted == periods
    assert {status: sum(row[3] == status for row in persisted) for status in ("DELIVERED", "PLANNED", "CANCELLED")} == {
        "DELIVERED": 1690, "PLANNED": 5328, "CANCELLED": 138,
    }


def test_reproducible_across_independent_databases(db, populated):
    connection, original = populated
    repeated = adapter.populate_generated_inputs(db, "run", **PATHS)
    assert db.in_transaction
    assert repeated == original
    snapshots = "SELECT input_name, record_count, content_fingerprint FROM orchestration_inputs ORDER BY input_name"
    assert db.execute(snapshots).fetchall() == connection.execute(snapshots).fetchall()
    db.rollback()
    assert not db.in_transaction
    assert db.execute("SELECT COUNT(*) FROM contracts").fetchone() == (0,)
    assert db.execute("SELECT COUNT(*) FROM orchestration_runs").fetchone() == (0,)


def test_duplicate_success_is_rejected_without_changing_population(populated):
    connection, _ = populated
    with pytest.raises(adapter.InputInfrastructureError, match="already exists"):
        adapter.populate_generated_inputs(connection, "run", **PATHS)
    assert connection.in_transaction
    assert connection.execute("SELECT COUNT(*) FROM contracts").fetchone() == (1000,)


def test_existing_pending_steps_are_used(db):
    db.executemany(
        "INSERT INTO orchestration_steps (orchestration_run_id, step_name, step_order, status) VALUES ('run', ?, ?, 'PENDING')",
        [("2A", 1), ("3", 2)],
    )
    adapter.populate_generated_inputs(db, "run", **PATHS)
    assert db.execute("SELECT status FROM orchestration_steps ORDER BY step_order").fetchall() == [("SUCCESS",), ("SUCCESS",)]
    assert db.in_transaction


def test_custom_graph_steps_are_reused(db):
    db.executemany(
        "INSERT INTO orchestration_steps (orchestration_run_id, step_name, step_order, status) VALUES ('run', ?, ?, 'PENDING')",
        [("MIGRATIONS", 1), ("STAGE_2A_INPUTS", 2), ("STAGE_3_INPUTS", 3)],
    )
    db.execute("INSERT INTO orchestration_step_dependencies VALUES ('run', 'STAGE_3_INPUTS', 'STAGE_2A_INPUTS')")
    adapter.populate_generated_inputs(
        db, "run", **PATHS, stage2a_step="STAGE_2A_INPUTS", stage3_step="STAGE_3_INPUTS",
        stage2a_order=2, stage3_order=3,
    )
    assert db.execute("SELECT step_name, step_order, status FROM orchestration_steps ORDER BY step_order").fetchall() == [
        ("MIGRATIONS", 1, "PENDING"), ("STAGE_2A_INPUTS", 2, "SUCCESS"), ("STAGE_3_INPUTS", 3, "SUCCESS"),
    ]
    assert db.execute("SELECT step_name, depends_on_step_name FROM orchestration_step_dependencies").fetchall() == [
        ("STAGE_3_INPUTS", "STAGE_2A_INPUTS"),
    ]
    assert db.execute("SELECT COUNT(*) FROM orchestration_controls WHERE step_name='STAGE_3_INPUTS' AND status='PASS'").fetchone()[0] > 0


def test_custom_graph_rejects_mismatched_existing_order(db):
    db.execute(
        "INSERT INTO orchestration_steps (orchestration_run_id, step_name, step_order, status) VALUES ('run', 'STAGE_2A_INPUTS', 4, 'PENDING')"
    )
    with pytest.raises(adapter.InputInfrastructureError, match="unexpected order"):
        adapter.populate_generated_inputs(
            db, "run", **PATHS, stage2a_step="STAGE_2A_INPUTS", stage3_step="STAGE_3_INPUTS",
            stage2a_order=2, stage3_order=3,
        )
    assert db.execute("SELECT step_name FROM orchestration_steps").fetchall() == [("STAGE_2A_INPUTS",)]


def test_custom_graph_failure_uses_supplied_step_names(db, tmp_path):
    db.executemany(
        "INSERT INTO orchestration_steps (orchestration_run_id, step_name, step_order, status) VALUES ('run', ?, ?, 'PENDING')",
        [("STAGE_2A_INPUTS", 2), ("STAGE_3_INPUTS", 3)],
    )
    with pytest.raises(FileNotFoundError):
        adapter.populate_generated_inputs(
            db, "run", **{**PATHS, "stage3_path": tmp_path / "missing.toml"},
            stage2a_step="STAGE_2A_INPUTS", stage3_step="STAGE_3_INPUTS", stage2a_order=2, stage3_order=3,
        )
    assert db.execute("SELECT step_name, status FROM orchestration_steps ORDER BY step_order").fetchall() == [
        ("STAGE_2A_INPUTS", "FAILED"), ("STAGE_3_INPUTS", "BLOCKED"),
    ]
    assert db.execute("SELECT step_name, status FROM orchestration_controls").fetchall() == [
        ("STAGE_2A_INPUTS", "FAIL"),
    ]


def test_foreign_keys_and_caller_transaction_are_required(prepared_database, tmp_path):
    path = tmp_path / "no-fk.sqlite"
    shutil.copyfile(prepared_database, path)
    connection = sqlite3.connect(path)
    try:
        with pytest.raises(adapter.InputInfrastructureError, match="Foreign-key"):
            adapter.populate_generated_inputs(connection, "run", **PATHS)
        connection.execute("PRAGMA foreign_keys=ON")
        with pytest.raises(adapter.InputInfrastructureError, match="caller-owned transaction"):
            adapter.populate_generated_inputs(connection, "run", **PATHS)
        assert not connection.in_transaction
    finally:
        connection.close()


@pytest.mark.parametrize("damage", ["missing", "malformed"])
def test_target_schema_failure_retains_controlled_evidence(prepared_database, tmp_path, damage):
    path = tmp_path / "damaged.sqlite"
    shutil.copyfile(prepared_database, path)
    connection = sqlite3.connect(path)
    try:
        connection.execute("DROP TABLE spot_prices")
        if damage == "malformed":
            connection.execute("CREATE TABLE spot_prices (price_date TEXT)")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(
            "INSERT INTO orchestration_runs VALUES ('run', 'RUNNING', '2026-01-01T00:00:00Z', "
            "'2026-01-01T00:00:00Z', NULL, '{}', NULL, NULL)"
        )
        with pytest.raises(adapter.InputInfrastructureError, match="spot_prices"):
            adapter.populate_generated_inputs(connection, "run", **PATHS)
        assert_failure(connection, "2A", "3")
    finally:
        connection.close()


def test_evidence_schema_failure_does_not_claim_recorded_evidence(prepared_database, tmp_path):
    path = tmp_path / "missing-evidence.sqlite"
    shutil.copyfile(prepared_database, path)
    connection = sqlite3.connect(path)
    try:
        connection.execute("DROP TABLE orchestration_controls")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(
            "INSERT INTO orchestration_runs VALUES ('run', 'RUNNING', '2026-01-01T00:00:00Z', "
            "'2026-01-01T00:00:00Z', NULL, '{}', NULL, NULL)"
        )
        with pytest.raises(adapter.InputInfrastructureError, match="evidence infrastructure"):
            adapter.populate_generated_inputs(connection, "run", **PATHS)
        assert connection.in_transaction
        assert connection.execute("SELECT COUNT(*) FROM orchestration_steps").fetchone() == (0,)
    finally:
        connection.close()


def test_unexpected_target_trigger_is_rejected_without_firing(db):
    db.execute(
        "CREATE TRIGGER unexpected_market_trigger BEFORE INSERT ON markets "
        "BEGIN SELECT RAISE(ROLLBACK, 'must not run'); END"
    )
    with pytest.raises(adapter.InputInfrastructureError, match="unexpected trigger"):
        adapter.populate_generated_inputs(db, "run", **PATHS)
    assert_failure(db, "2A", "3")


def assert_failure(connection, failed, blocked):
    assert connection.in_transaction
    assert connection.execute("SELECT step_name, status FROM orchestration_steps ORDER BY step_order").fetchall() == [
        ("2A", "FAILED"),
        ("3", "FAILED" if failed == "3" else "BLOCKED"),
    ]
    diagnostic = connection.execute(
        "SELECT failure_diagnostic FROM orchestration_steps WHERE step_name=?", (failed,)
    ).fetchone()[0]
    assert diagnostic
    assert connection.execute(
        "SELECT COUNT(*) FROM orchestration_controls WHERE status='PASS'"
    ).fetchone() == (0,)
    assert connection.execute(
        "SELECT step_name, status, evidence FROM orchestration_controls"
    ).fetchone() == (failed, "FAIL", diagnostic)
    assert connection.execute(
        "SELECT depends_on_step_name FROM orchestration_step_dependencies WHERE step_name='3'"
    ).fetchone() == ("2A",)
    for table in adapter.DATASETS:
        if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            assert connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)
    assert blocked != failed


@pytest.mark.parametrize("change", ["unknown", "incomplete", "mismatch"])
def test_invalid_market_definitions_fail_atomically(db, tmp_path, change, monkeypatch):
    text = STAGE3.read_text(encoding="utf-8")
    if change == "unknown":
        text = text.replace('market_id = "APN"', 'market_id = "XYZ"', 1)
    elif change == "incomplete":
        text = text.replace('market_name = "Alpine Power North"\n', "", 1)
    else:
        text = text.replace('market_name = "Alpine Power North"', 'market_name = "Changed"', 1)
    path = tmp_path / "stage3-invalid.toml"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(adapter, "generate_contracts", lambda config: pytest.fail("Stage 3 must not run"))
    with pytest.raises((ValueError, KeyError)):
        adapter.populate_generated_inputs(db, "run", **{**PATHS, "stage3_path": path})
    assert_failure(db, "2A", "3")


def test_generated_row_failure_rolls_back_both_stages_and_retains_original_diagnostic(db, monkeypatch):
    generator = adapter.generate_contracts

    def invalid_contracts(config):
        result = generator(config)
        result.contracts[0]["nominal_period_quantity_mwh"] = -1.0
        return result

    monkeypatch.setattr(adapter, "generate_contracts", invalid_contracts)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed") as error:
        adapter.populate_generated_inputs(db, "run", **PATHS)
    assert_failure(db, "3", "2A")
    diagnostic = db.execute("SELECT failure_diagnostic FROM orchestration_steps WHERE step_name='3'").fetchone()[0]
    assert str(error.value) in diagnostic
    db.commit()
    assert not db.in_transaction
    assert db.execute("SELECT status FROM orchestration_steps WHERE step_name='3'").fetchone() == ("FAILED",)


def test_missing_configuration_retains_missing_input_evidence(db, tmp_path):
    missing = tmp_path / "missing.toml"
    with pytest.raises(FileNotFoundError):
        adapter.populate_generated_inputs(db, "run", **{**PATHS, "stage3_path": missing})
    assert_failure(db, "2A", "3")
    record = db.execute(
        "SELECT presence_status, source_reference, status_reason FROM orchestration_inputs WHERE input_name='stage3_config'"
    ).fetchone()
    assert record[0:2] == ("MISSING", str(missing))
    assert record[2]


def test_missing_generated_settlement_is_rejected(db, monkeypatch):
    generator = adapter.generate_contracts

    def incomplete(config):
        result = generator(config)
        result.settlement_periods.pop()
        return result

    monkeypatch.setattr(adapter, "generate_contracts", incomplete)
    with pytest.raises(adapter.InputPopulationError, match="contract_settlement_periods"):
        adapter.populate_generated_inputs(db, "run", **PATHS)
    assert_failure(db, "3", "2A")
