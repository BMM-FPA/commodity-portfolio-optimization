import shutil
import sqlite3
from pathlib import Path

import pytest

from commodity_analytics import orchestration


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config"
MIGRATIONS = ROOT / "sql" / "sqlite"
ARGS = {
    "stage2a_path": CONFIG / "stage2a.toml",
    "stage3_path": CONFIG / "stage3.toml",
    "seeds_path": CONFIG / "seeds.toml",
}
CUTOFF = "2026-01-01T00:00:00Z"


def create(path, **kwargs):
    return orchestration.create_database(path, "run", CUTOFF, **{**ARGS, **kwargs})


def copy_migrations(tmp_path):
    destination = tmp_path / "migrations"
    destination.mkdir()
    for path in MIGRATIONS.glob("*.sql"):
        shutil.copyfile(path, destination / path.name)
    return destination


def test_existing_file_directory_and_bad_parent_are_refused(tmp_path):
    existing = tmp_path / "existing.sqlite"
    existing.write_bytes(b"untouched")
    with pytest.raises(FileExistsError):
        create(existing)
    assert existing.read_bytes() == b"untouched"
    with pytest.raises(OSError):
        create(tmp_path)
    with pytest.raises(OSError):
        create(tmp_path / "missing" / "database.sqlite")
    parent_file = tmp_path / "parent"
    parent_file.write_bytes(b"not a directory")
    with pytest.raises(OSError):
        create(parent_file / "database.sqlite")


@pytest.mark.parametrize("cutoff", ["invalid", "2026-01-01T00:00:00", "2026-01-01T00:00:00+01:00"])
def test_invalid_cutoff_does_not_create_file(tmp_path, cutoff):
    path = tmp_path / "bad.sqlite"
    with pytest.raises(ValueError, match="UTC"):
        orchestration.create_database(path, "run", cutoff, **ARGS)
    assert not path.exists()


@pytest.mark.parametrize("damage", ["missing", "duplicate", "misnumbered", "badname"])
def test_migration_inventory_failure_retains_empty_file(tmp_path, damage):
    directory = copy_migrations(tmp_path)
    if damage == "missing":
        (directory / orchestration.MIGRATION_NAMES[4]).unlink()
    elif damage == "duplicate":
        shutil.copyfile(directory / orchestration.MIGRATION_NAMES[4], directory / "005_duplicate.sql")
    elif damage == "misnumbered":
        (directory / orchestration.MIGRATION_NAMES[4]).rename(directory / "018_valuation_results.sql")
    else:
        (directory / "bad.sql").write_text("SELECT 1;", encoding="utf-8")
    path = tmp_path / "incomplete.sqlite"
    with pytest.raises(orchestration.OrchestrationError) as error:
        create(path, migration_directory=directory)
    assert path.exists()
    assert "must not be retried" in " ".join(error.value.__notes__)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone() == (0,)


@pytest.mark.parametrize("index", [1, 17])
def test_migration_failure_retains_database_without_claiming_run(tmp_path, index):
    directory = copy_migrations(tmp_path)
    migration = directory / orchestration.MIGRATION_NAMES[index - 1]
    with migration.open("a", encoding="utf-8") as file:
        file.write("\nTHIS IS NOT SQL;\n")
    path = tmp_path / "incomplete.sqlite"
    with pytest.raises(sqlite3.Error) as error:
        create(path, migration_directory=directory)
    notes = " ".join(error.value.__notes__)
    assert migration.name in notes
    assert "not persisted" in notes
    assert "must not be retried" in notes
    assert path.exists()
    with sqlite3.connect(path) as connection:
        table_exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='orchestration_runs'"
        ).fetchone()
        if table_exists:
            assert connection.execute("SELECT COUNT(*) FROM orchestration_runs").fetchone() == (0,)


def test_missing_configuration_retains_failed_graph_before_terminalisation(tmp_path):
    path = tmp_path / "failed.sqlite"
    with pytest.raises(FileNotFoundError):
        create(path, stage3_path=tmp_path / "missing.toml")
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        assert connection.execute("SELECT status, failure_phase FROM orchestration_runs").fetchone() == ("FAILED", "STAGE_2A_INPUTS")
        statuses = dict(connection.execute("SELECT step_name, status FROM orchestration_steps"))
        assert statuses["MIGRATIONS"] == "SUCCESS"
        assert statuses["STAGE_2A_INPUTS"] == "FAILED"
        assert all(statuses[name] == "BLOCKED" for name in orchestration.STEPS[2:])
        assert connection.execute("SELECT status FROM orchestration_controls").fetchall() == [("FAIL",)]
        assert connection.execute("SELECT COUNT(*) FROM contracts").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM markets").fetchone() == (0,)
        assert connection.execute(
            "SELECT presence_status FROM orchestration_inputs WHERE input_name='stage3_config'"
        ).fetchone() == ("MISSING",)
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute(
                "INSERT INTO orchestration_controls VALUES ('run', NULL, 'late', 'FAIL', NULL, NULL, 'late')"
            )
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_step3_failure_rolls_back_stage2_and_retains_failure(tmp_path, monkeypatch):
    from commodity_analytics import orchestration_inputs

    def fail(_config):
        raise ValueError("deliberate Stage 3 failure")

    monkeypatch.setattr(orchestration_inputs, "generate_contracts", fail)
    path = tmp_path / "stage3-failed.sqlite"
    with pytest.raises(ValueError, match="deliberate Stage 3 failure"):
        create(path)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT status, failure_phase FROM orchestration_runs").fetchone() == ("FAILED", "STAGE_3_INPUTS")
        assert connection.execute(
            "SELECT step_name, status FROM orchestration_steps ORDER BY step_order LIMIT 3"
        ).fetchall() == [("MIGRATIONS", "SUCCESS"), ("STAGE_2A_INPUTS", "FAILED"), ("STAGE_3_INPUTS", "FAILED")]
        assert connection.execute("SELECT COUNT(*) FROM markets").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM orchestration_controls WHERE status='PASS'").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM orchestration_inputs WHERE input_kind='SEED'").fetchone() == (7,)
        assert connection.execute("SELECT COUNT(*) FROM orchestration_steps WHERE status='PENDING'").fetchone() == (0,)


def test_post_population_control_failure_rolls_back_data(tmp_path, monkeypatch):
    def fail(*args):
        raise orchestration.OrchestrationError("fingerprint control failed")

    monkeypatch.setattr(orchestration, "_verify_population", fail)
    path = tmp_path / "control-failed.sqlite"
    with pytest.raises(orchestration.OrchestrationError, match="fingerprint control failed"):
        create(path)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT status, failure_phase FROM orchestration_runs").fetchone() == ("FAILED", "STAGE_3_INPUTS")
        assert connection.execute("SELECT COUNT(*) FROM contracts").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM markets").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM orchestration_controls WHERE status='PASS'").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM orchestration_inputs WHERE input_kind='MIGRATION'").fetchone() == (17,)
        assert connection.execute("SELECT COUNT(*) FROM orchestration_steps WHERE status='PENDING'").fetchone() == (0,)


def test_monitoring_cutoff_cli_and_fresh_run_identity(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(orchestration, "create_database", lambda *args, **kwargs: calls.append((args, kwargs)))
    code = orchestration.main([
        "--database", str(tmp_path / "new.sqlite"), "--run-id", "id",
        "--monitoring-cutoff-utc", CUTOFF, "--stage2a-config", str(ARGS["stage2a_path"]),
        "--stage3-config", str(ARGS["stage3_path"]), "--seed-config", str(ARGS["seeds_path"]),
    ])
    assert code == 0
    assert calls[0][0] == (str(tmp_path / "new.sqlite"), "id", CUTOFF)
    assert "remains RUNNING" in capsys.readouterr().out


def test_cli_can_opt_in_to_stage5d_with_configuration_directory(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(orchestration, "create_database", lambda *args, **kwargs: calls.append(kwargs))
    code = orchestration.main([
        "--database", str(tmp_path / "new.sqlite"), "--run-id", "id",
        "--monitoring-cutoff-utc", CUTOFF, "--stage2a-config", str(ARGS["stage2a_path"]),
        "--stage3-config", str(ARGS["stage3_path"]), "--seed-config", str(ARGS["seeds_path"]),
        "--through-stage5d", "--configuration-directory", str(CONFIG),
    ])
    assert code == 0
    assert calls[0]["through_stage5d"] is True
    assert calls[0]["configuration_directory"] == str(CONFIG)
    assert "Step 4 through Stage 5D" in capsys.readouterr().out


def test_migration_execution_order_and_snapshot_bytes(tmp_path, monkeypatch):
    directory = copy_migrations(tmp_path)
    for number, name in enumerate(orchestration.MIGRATION_NAMES, 1):
        with (directory / name).open("a", encoding="utf-8") as file:
            file.write(f"\nCREATE TABLE migration_marker_{number:03d} (value INTEGER);\n")
    original = orchestration.populate_generated_inputs
    def checked_inputs(connection, *args, **kwargs):
        assert connection.execute("PRAGMA foreign_keys").fetchone() == (1,)
        return original(connection, *args, **kwargs)
    monkeypatch.setattr(orchestration, "populate_generated_inputs", checked_inputs)
    path = tmp_path / "ordered.sqlite"
    create(path, migration_directory=directory)
    with sqlite3.connect(path) as connection:
        markers = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'migration_marker_%' ORDER BY rowid"
        )]
        assert markers == [f"migration_marker_{number:03d}" for number in range(1, 18)]
        for name, digest, snapshot in connection.execute(
            "SELECT input_name, content_fingerprint, snapshot FROM orchestration_inputs WHERE input_kind='MIGRATION'"
        ):
            content = (directory / name.removeprefix("migration:")).read_bytes()
            assert digest == orchestration.hashlib.sha256(content).hexdigest()
            assert snapshot.encode("utf-8") == content
