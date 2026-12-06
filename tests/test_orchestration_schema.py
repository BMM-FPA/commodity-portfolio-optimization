import shutil
import sqlite3
from pathlib import Path

import pytest

from commodity_analytics.storage import apply_schema


ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = ROOT / "sql" / "sqlite"
PREVIOUS_MIGRATIONS = sorted(SQL_DIR.glob("0[0-1][0-9]_*.sql"))[:16]
MIGRATION = SQL_DIR / "017_orchestration.sql"
START = "2026-01-01T00:00:00Z"
END = "2026-01-01T00:01:00Z"
DIGEST = "a" * 64


@pytest.fixture(scope="module")
def previous_database(tmp_path_factory):
    path = tmp_path_factory.mktemp("orchestration-baseline") / "baseline.sqlite"
    assert [int(path.name[:3]) for path in PREVIOUS_MIGRATIONS] == list(range(1, 17))
    apply_schema(path, PREVIOUS_MIGRATIONS)
    return path


@pytest.fixture
def db(previous_database, tmp_path):
    path = tmp_path / "orchestration.sqlite"
    shutil.copyfile(previous_database, path)
    apply_schema(path, [MIGRATION])
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    yield connection
    connection.close()


def insert_run(db, run_id="run", status="RUNNING", started=START, completed=None,
               phase=None, diagnostic=None, cutoff=START):
    db.execute(
        "INSERT INTO orchestration_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (run_id, status, cutoff, started, completed, "{}", phase, diagnostic),
    )


def insert_step(db, name="A", order=1, status="PENDING", started=None, completed=None,
                diagnostic=None, run_id="run"):
    db.execute(
        "INSERT INTO orchestration_steps VALUES (?, ?, ?, NULL, ?, ?, ?, ?, NULL)",
        (run_id, name, order, status, started, completed, diagnostic),
    )


def insert_input(db, name="input", status="PRESENT", count=1, fingerprint=DIGEST,
                 snapshot="snapshot", reference=None, reason=None, run_id="run"):
    db.execute(
        "INSERT INTO orchestration_inputs VALUES (?, ?, 'CONFIG', 'scope', ?, ?, ?, ?, ?, ?)",
        (run_id, name, status, count, fingerprint, snapshot, reference, reason),
    )


def insert_control(db, name="control", step=None, status="PASS", run_id="run"):
    db.execute(
        "INSERT INTO orchestration_controls VALUES (?, ?, ?, ?, 'expected', 'observed', 'evidence')",
        (run_id, step, name, status),
    )


def test_migration_adds_expected_objects_without_modifying_existing_schema_or_data(previous_database, tmp_path):
    path = tmp_path / "comparison.sqlite"
    shutil.copyfile(previous_database, path)
    connection = sqlite3.connect(path)
    before_schema = connection.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
    ).fetchall()
    tables = [row[1] for row in before_schema if row[0] == "table"]
    before_data = {table: connection.execute(f'SELECT * FROM "{table}"').fetchall() for table in tables}
    connection.close()

    apply_schema(path, [MIGRATION])
    connection = sqlite3.connect(path)
    try:
        after_schema = connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()
        assert set(before_schema) <= set(after_schema)
        assert before_data == {table: connection.execute(f'SELECT * FROM "{table}"').fetchall() for table in tables}
        additions = {(row[0], row[1]) for row in after_schema if row not in before_schema}
        assert {name for kind, name in additions if kind == "table"} == {
            "orchestration_runs", "orchestration_steps", "orchestration_step_dependencies",
            "orchestration_inputs", "orchestration_controls",
        }
        assert {name for kind, name in additions if kind == "index"} == {
            "idx_orchestration_controls_run", "idx_orchestration_controls_step",
            "idx_orchestration_dependencies_prerequisite",
        }
        triggers = {
            "trg_orchestration_dependency_insert_order", "trg_orchestration_dependency_update_order",
            "trg_orchestration_step_update_order",
        }
        triggers |= {f"trg_orchestration_runs_immutable_{action}" for action in ("insert", "update", "delete")}
        triggers |= {
            f"trg_orchestration_{table}_immutable_{action}"
            for table in ("steps", "dependencies", "inputs", "controls")
            for action in ("insert", "update", "delete")
        }
        assert {name for kind, name in additions if kind == "trigger"} == triggers
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_foreign_keys_and_dependency_order(db):
    insert_run(db)
    insert_run(db, "other")
    insert_step(db, "A", 1)
    insert_step(db, "B", 2)
    insert_step(db, "C", 3, run_id="other")
    with pytest.raises(sqlite3.IntegrityError):
        insert_step(db, run_id="absent")
    with pytest.raises(sqlite3.IntegrityError):
        insert_input(db, run_id="absent")
    with pytest.raises(sqlite3.IntegrityError):
        insert_control(db, step="absent")
    for step, prerequisite in (("B", "missing"), ("missing", "A"), ("B", "C"), ("A", "A"), ("A", "B")):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO orchestration_step_dependencies VALUES ('run', ?, ?)", (step, prerequisite))
    db.execute("INSERT INTO orchestration_step_dependencies VALUES ('run', 'B', 'A')")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO orchestration_step_dependencies VALUES ('run', 'B', 'A')")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE orchestration_step_dependencies SET step_name='A', depends_on_step_name='B'")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE orchestration_steps SET step_order=3 WHERE orchestration_run_id='run' AND step_name='A'")
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_unique_names_and_scoped_controls(db):
    insert_run(db)
    insert_step(db)
    insert_step(db, "B", 2)
    insert_input(db)
    insert_control(db)
    insert_control(db, step="A")
    insert_control(db, step="B")
    for operation in (
        lambda: insert_step(db, "A", 3),
        lambda: insert_step(db, "C", 2),
        lambda: insert_input(db),
        lambda: insert_control(db),
        lambda: insert_control(db, step="A"),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            operation()


@pytest.mark.parametrize(
    "status,started,completed,diagnostic",
    [
        ("PENDING", None, None, None), ("RUNNING", START, None, None),
        ("SUCCESS", START, END, None), ("FAILED", START, END, "failure"),
        ("BLOCKED", None, END, "upstream failure"),
    ],
)
def test_valid_step_states(db, status, started, completed, diagnostic):
    insert_run(db)
    insert_step(db, status=status, started=started, completed=completed, diagnostic=diagnostic)


@pytest.mark.parametrize(
    "status,started,completed,diagnostic",
    [
        ("UNKNOWN", None, None, None), ("PENDING", START, None, None),
        ("PENDING", None, END, None), ("RUNNING", None, None, None),
        ("RUNNING", START, END, None), ("SUCCESS", START, None, None),
        ("SUCCESS", START, END, "error"), ("FAILED", START, END, None),
        ("FAILED", START, END, " "), ("BLOCKED", None, END, None),
        ("BLOCKED", START, END, "error"), ("SUCCESS", "invalid", END, None),
        ("SUCCESS", "2026-02-30T00:00:00Z", END, None),
        ("SUCCESS", END, START, None),
    ],
)
def test_invalid_step_states(db, status, started, completed, diagnostic):
    insert_run(db)
    with pytest.raises(sqlite3.IntegrityError):
        insert_step(db, status=status, started=started, completed=completed, diagnostic=diagnostic)


@pytest.mark.parametrize(
    "status,completed,phase,diagnostic",
    [("RUNNING", None, None, None), ("SUCCESS", END, None, None), ("FAILED", END, "5A", "failure")],
)
def test_valid_run_states(db, status, completed, phase, diagnostic):
    insert_run(db, status=status, completed=completed, phase=phase, diagnostic=diagnostic)


@pytest.mark.parametrize(
    "status,started,completed,phase,diagnostic,cutoff",
    [
        ("UNKNOWN", START, None, None, None, START),
        ("RUNNING", START, END, None, None, START),
        ("SUCCESS", START, None, None, None, START),
        ("SUCCESS", START, END, None, "failure", START),
        ("FAILED", START, END, None, "failure", START),
        ("FAILED", START, END, "5A", None, START),
        ("FAILED", START, END, "5A", " ", START),
        ("SUCCESS", "invalid", END, None, None, START),
        ("SUCCESS", END, START, None, None, START),
        ("RUNNING", START, None, None, None, "invalid"),
        ("RUNNING", START, None, None, None, "2450000"),
    ],
)
def test_invalid_run_states(db, status, started, completed, phase, diagnostic, cutoff):
    with pytest.raises(sqlite3.IntegrityError):
        insert_run(db, status=status, started=started, completed=completed,
                   phase=phase, diagnostic=diagnostic, cutoff=cutoff)


def test_input_and_control_statuses(db):
    insert_run(db)
    insert_input(db)
    insert_input(db, "missing", "MISSING", None, None, None, reason="not found")
    insert_input(db, "invalid", "INVALID", 1, DIGEST, "bad data", reason="invalid")
    for status in ("PASS", "FAIL", "NOT_EVALUATED"):
        insert_control(db, status, status=status)
    for operation in (
        lambda: insert_input(db, "bad-status", "UNKNOWN"),
        lambda: insert_input(db, "bad-present", count=None),
        lambda: insert_input(db, "bad-hash", fingerprint="z" * 64),
        lambda: insert_input(db, "bad-source", snapshot=None),
        lambda: insert_input(db, "bad-missing", "MISSING", None, None, None),
        lambda: insert_input(db, "bad-invalid", "INVALID", reason=None),
        lambda: insert_control(db, "bad", status="UNKNOWN"),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            operation()


@pytest.mark.parametrize("terminal", ["SUCCESS", "FAILED"])
def test_terminal_run_and_all_evidence_are_immutable(db, terminal):
    insert_run(db)
    insert_run(db, "other")
    insert_step(db, "A", 1)
    insert_step(db, "B", 2)
    db.execute("INSERT INTO orchestration_step_dependencies VALUES ('run', 'B', 'A')")
    insert_input(db)
    insert_control(db, step="A")
    db.execute("UPDATE orchestration_inputs SET selection_scope='updated' WHERE orchestration_run_id='run'")
    db.execute("UPDATE orchestration_controls SET observed_value='updated' WHERE orchestration_run_id='run'")
    if terminal == "SUCCESS":
        db.execute(
            "UPDATE orchestration_steps SET status='SUCCESS', started_at=?, completed_at=? WHERE orchestration_run_id='run'",
            (START, END),
        )
    else:
        db.execute(
            "UPDATE orchestration_steps SET status='FAILED', started_at=?, completed_at=?, failure_diagnostic='failure' WHERE orchestration_run_id='run' AND step_name='A'",
            (START, END),
        )
        db.execute(
            "UPDATE orchestration_steps SET status='BLOCKED', completed_at=?, failure_diagnostic='A failed' WHERE orchestration_run_id='run' AND step_name='B'",
            (END,),
        )
    db.execute(
        "UPDATE orchestration_runs SET status=?, completed_at=?, failure_phase=?, failure_diagnostic=? WHERE orchestration_run_id='run'",
        (terminal, END, "5A" if terminal == "FAILED" else None, "failure" if terminal == "FAILED" else None),
    )

    operations = [
        "UPDATE orchestration_runs SET environment_evidence='changed' WHERE orchestration_run_id='run'",
        "DELETE FROM orchestration_runs WHERE orchestration_run_id='run'",
        f"INSERT OR REPLACE INTO orchestration_runs VALUES ('run', 'RUNNING', '{START}', '{START}', NULL, '{{}}', NULL, NULL)",
        "UPDATE OR REPLACE orchestration_runs SET orchestration_run_id='run' WHERE orchestration_run_id='other'",
        "UPDATE orchestration_steps SET evidence='changed' WHERE orchestration_run_id='run'",
        "UPDATE orchestration_step_dependencies SET step_name='B' WHERE orchestration_run_id='run'",
        "UPDATE orchestration_inputs SET orchestration_run_id='other' WHERE orchestration_run_id='run'",
        "UPDATE orchestration_controls SET evidence='changed' WHERE orchestration_run_id='run'",
        "DELETE FROM orchestration_steps WHERE orchestration_run_id='run'",
        "DELETE FROM orchestration_step_dependencies WHERE orchestration_run_id='run'",
        "DELETE FROM orchestration_inputs WHERE orchestration_run_id='run'",
        "DELETE FROM orchestration_controls WHERE orchestration_run_id='run'",
        "INSERT INTO orchestration_steps VALUES ('run', 'C', 3, NULL, 'PENDING', NULL, NULL, NULL, NULL)",
        "INSERT INTO orchestration_step_dependencies VALUES ('run', 'B', 'A')",
        f"INSERT INTO orchestration_inputs VALUES ('run', 'new', 'CONFIG', 'scope', 'PRESENT', 1, '{DIGEST}', 'snapshot', NULL, NULL)",
        "INSERT INTO orchestration_controls VALUES ('run', NULL, 'new', 'PASS', NULL, NULL, 'evidence')",
    ]
    for operation in operations:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            db.execute(operation)
    insert_input(db, "other-input", run_id="other")
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        db.execute("UPDATE orchestration_inputs SET orchestration_run_id='run' WHERE input_name='other-input'")
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
