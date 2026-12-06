PRAGMA foreign_keys = ON;
BEGIN IMMEDIATE;

CREATE TABLE orchestration_runs (
    orchestration_run_id TEXT PRIMARY KEY NOT NULL CHECK (length(trim(orchestration_run_id)) > 0),
    status TEXT NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    monitoring_cutoff_utc TEXT NOT NULL CHECK (
        substr(monitoring_cutoff_utc, 1, 19) GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9][T ][0-9][0-9]:[0-9][0-9]:[0-9][0-9]'
        AND julianday(monitoring_cutoff_utc) IS NOT NULL
        AND substr(monitoring_cutoff_utc, 1, 10) = strftime('%Y-%m-%d', julianday(substr(monitoring_cutoff_utc, 1, 10)))
    ),
    started_at TEXT NOT NULL CHECK (
        substr(started_at, 1, 19) GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9][T ][0-9][0-9]:[0-9][0-9]:[0-9][0-9]'
        AND julianday(started_at) IS NOT NULL
        AND substr(started_at, 1, 10) = strftime('%Y-%m-%d', julianday(substr(started_at, 1, 10)))
    ),
    completed_at TEXT CHECK (completed_at IS NULL OR (
        substr(completed_at, 1, 19) GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9][T ][0-9][0-9]:[0-9][0-9]:[0-9][0-9]'
        AND julianday(completed_at) IS NOT NULL
        AND substr(completed_at, 1, 10) = strftime('%Y-%m-%d', julianday(substr(completed_at, 1, 10)))
    )),
    environment_evidence TEXT NOT NULL CHECK (length(trim(environment_evidence)) > 0),
    failure_phase TEXT,
    failure_diagnostic TEXT,
    CHECK (
        (status = 'RUNNING' AND completed_at IS NULL AND failure_phase IS NULL AND failure_diagnostic IS NULL)
        OR (status = 'SUCCESS' AND completed_at IS NOT NULL AND failure_phase IS NULL AND failure_diagnostic IS NULL)
        OR (status = 'FAILED' AND completed_at IS NOT NULL
            AND failure_phase IS NOT NULL AND length(trim(failure_phase)) > 0
            AND failure_diagnostic IS NOT NULL AND length(trim(failure_diagnostic)) > 0)
    ),
    CHECK (completed_at IS NULL OR julianday(completed_at) >= julianday(started_at))
);

CREATE TABLE orchestration_steps (
    orchestration_run_id TEXT NOT NULL REFERENCES orchestration_runs,
    step_name TEXT NOT NULL CHECK (length(trim(step_name)) > 0),
    step_order INTEGER NOT NULL CHECK (typeof(step_order) = 'integer' AND step_order > 0),
    native_run_id TEXT CHECK (native_run_id IS NULL OR length(trim(native_run_id)) > 0),
    status TEXT NOT NULL CHECK (status IN ('PENDING', 'RUNNING', 'SUCCESS', 'FAILED', 'BLOCKED')),
    started_at TEXT CHECK (started_at IS NULL OR (
        substr(started_at, 1, 19) GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9][T ][0-9][0-9]:[0-9][0-9]:[0-9][0-9]'
        AND julianday(started_at) IS NOT NULL
        AND substr(started_at, 1, 10) = strftime('%Y-%m-%d', julianday(substr(started_at, 1, 10)))
    )),
    completed_at TEXT CHECK (completed_at IS NULL OR (
        substr(completed_at, 1, 19) GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9][T ][0-9][0-9]:[0-9][0-9]:[0-9][0-9]'
        AND julianday(completed_at) IS NOT NULL
        AND substr(completed_at, 1, 10) = strftime('%Y-%m-%d', julianday(substr(completed_at, 1, 10)))
    )),
    failure_diagnostic TEXT,
    evidence TEXT,
    PRIMARY KEY (orchestration_run_id, step_name),
    UNIQUE (orchestration_run_id, step_order),
    CHECK (
        (status = 'PENDING' AND started_at IS NULL AND completed_at IS NULL AND failure_diagnostic IS NULL)
        OR (status = 'RUNNING' AND started_at IS NOT NULL AND completed_at IS NULL AND failure_diagnostic IS NULL)
        OR (status = 'SUCCESS' AND started_at IS NOT NULL AND completed_at IS NOT NULL AND failure_diagnostic IS NULL)
        OR (status = 'FAILED' AND started_at IS NOT NULL AND completed_at IS NOT NULL
            AND failure_diagnostic IS NOT NULL AND length(trim(failure_diagnostic)) > 0)
        OR (status = 'BLOCKED' AND started_at IS NULL AND completed_at IS NOT NULL
            AND failure_diagnostic IS NOT NULL AND length(trim(failure_diagnostic)) > 0)
    ),
    CHECK (started_at IS NULL OR completed_at IS NULL OR julianday(completed_at) >= julianday(started_at))
);

CREATE TABLE orchestration_step_dependencies (
    orchestration_run_id TEXT NOT NULL,
    step_name TEXT NOT NULL,
    depends_on_step_name TEXT NOT NULL,
    PRIMARY KEY (orchestration_run_id, step_name, depends_on_step_name),
    FOREIGN KEY (orchestration_run_id, step_name)
        REFERENCES orchestration_steps (orchestration_run_id, step_name),
    FOREIGN KEY (orchestration_run_id, depends_on_step_name)
        REFERENCES orchestration_steps (orchestration_run_id, step_name),
    CHECK (step_name <> depends_on_step_name)
);

CREATE TABLE orchestration_inputs (
    orchestration_run_id TEXT NOT NULL REFERENCES orchestration_runs,
    input_name TEXT NOT NULL CHECK (length(trim(input_name)) > 0),
    input_kind TEXT NOT NULL CHECK (length(trim(input_kind)) > 0),
    selection_scope TEXT NOT NULL CHECK (length(trim(selection_scope)) > 0),
    presence_status TEXT NOT NULL CHECK (presence_status IN ('PRESENT', 'MISSING', 'INVALID')),
    record_count INTEGER CHECK (record_count IS NULL OR (typeof(record_count) = 'integer' AND record_count >= 0)),
    content_fingerprint TEXT CHECK (content_fingerprint IS NULL OR
        (length(content_fingerprint) = 64 AND content_fingerprint NOT GLOB '*[^0-9a-fA-F]*')),
    snapshot TEXT,
    source_reference TEXT,
    status_reason TEXT,
    PRIMARY KEY (orchestration_run_id, input_name),
    CHECK (
        (presence_status = 'PRESENT' AND record_count IS NOT NULL AND content_fingerprint IS NOT NULL
            AND (snapshot IS NOT NULL OR source_reference IS NOT NULL) AND status_reason IS NULL)
        OR (presence_status = 'MISSING' AND record_count IS NULL AND content_fingerprint IS NULL
            AND status_reason IS NOT NULL AND length(trim(status_reason)) > 0)
        OR (presence_status = 'INVALID' AND status_reason IS NOT NULL AND length(trim(status_reason)) > 0)
    )
);

CREATE TABLE orchestration_controls (
    orchestration_run_id TEXT NOT NULL REFERENCES orchestration_runs,
    step_name TEXT,
    control_name TEXT NOT NULL CHECK (length(trim(control_name)) > 0),
    status TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL', 'NOT_EVALUATED')),
    expected_value TEXT,
    observed_value TEXT,
    evidence TEXT NOT NULL CHECK (length(trim(evidence)) > 0),
    FOREIGN KEY (orchestration_run_id, step_name)
        REFERENCES orchestration_steps (orchestration_run_id, step_name)
);

CREATE UNIQUE INDEX idx_orchestration_controls_run
    ON orchestration_controls (orchestration_run_id, control_name) WHERE step_name IS NULL;
CREATE UNIQUE INDEX idx_orchestration_controls_step
    ON orchestration_controls (orchestration_run_id, step_name, control_name) WHERE step_name IS NOT NULL;
CREATE INDEX idx_orchestration_dependencies_prerequisite
    ON orchestration_step_dependencies (orchestration_run_id, depends_on_step_name);

CREATE TRIGGER trg_orchestration_dependency_insert_order
BEFORE INSERT ON orchestration_step_dependencies
WHEN EXISTS (
    SELECT 1 FROM orchestration_steps AS step
    JOIN orchestration_steps AS prerequisite
      ON prerequisite.orchestration_run_id = step.orchestration_run_id
    WHERE step.orchestration_run_id = NEW.orchestration_run_id
      AND step.step_name = NEW.step_name AND prerequisite.step_name = NEW.depends_on_step_name
      AND prerequisite.step_order >= step.step_order
)
BEGIN
    SELECT RAISE(ABORT, 'Dependency must precede its step');
END;

CREATE TRIGGER trg_orchestration_dependency_update_order
BEFORE UPDATE ON orchestration_step_dependencies
WHEN EXISTS (
    SELECT 1 FROM orchestration_steps AS step
    JOIN orchestration_steps AS prerequisite
      ON prerequisite.orchestration_run_id = step.orchestration_run_id
    WHERE step.orchestration_run_id = NEW.orchestration_run_id
      AND step.step_name = NEW.step_name AND prerequisite.step_name = NEW.depends_on_step_name
      AND prerequisite.step_order >= step.step_order
)
BEGIN
    SELECT RAISE(ABORT, 'Dependency must precede its step');
END;

CREATE TRIGGER trg_orchestration_step_update_order
BEFORE UPDATE OF step_order ON orchestration_steps
WHEN EXISTS (
    SELECT 1 FROM orchestration_step_dependencies AS dependency
    JOIN orchestration_steps AS other ON other.orchestration_run_id = dependency.orchestration_run_id
    WHERE dependency.orchestration_run_id = OLD.orchestration_run_id
      AND ((dependency.step_name = OLD.step_name AND other.step_name = dependency.depends_on_step_name
            AND other.step_order >= NEW.step_order)
        OR (dependency.depends_on_step_name = OLD.step_name AND other.step_name = dependency.step_name
            AND NEW.step_order >= other.step_order))
)
BEGIN
    SELECT RAISE(ABORT, 'Dependency must precede its step');
END;

CREATE TRIGGER trg_orchestration_runs_immutable_insert
BEFORE INSERT ON orchestration_runs
WHEN EXISTS (SELECT 1 FROM orchestration_runs WHERE orchestration_run_id = NEW.orchestration_run_id AND status <> 'RUNNING')
BEGIN SELECT RAISE(ABORT, 'Terminal orchestration run is immutable'); END;
CREATE TRIGGER trg_orchestration_runs_immutable_update
BEFORE UPDATE ON orchestration_runs
WHEN OLD.status IN ('SUCCESS', 'FAILED') OR EXISTS (
    SELECT 1 FROM orchestration_runs
    WHERE orchestration_run_id = NEW.orchestration_run_id AND status <> 'RUNNING'
)
BEGIN SELECT RAISE(ABORT, 'Terminal orchestration run is immutable'); END;
CREATE TRIGGER trg_orchestration_runs_immutable_delete
BEFORE DELETE ON orchestration_runs WHEN OLD.status IN ('SUCCESS', 'FAILED')
BEGIN SELECT RAISE(ABORT, 'Terminal orchestration run is immutable'); END;

CREATE TRIGGER trg_orchestration_steps_immutable_insert
BEFORE INSERT ON orchestration_steps
WHEN EXISTS (SELECT 1 FROM orchestration_runs WHERE orchestration_run_id = NEW.orchestration_run_id AND status <> 'RUNNING')
BEGIN SELECT RAISE(ABORT, 'Terminal orchestration evidence is immutable'); END;
CREATE TRIGGER trg_orchestration_steps_immutable_update
BEFORE UPDATE ON orchestration_steps
WHEN EXISTS (SELECT 1 FROM orchestration_runs WHERE orchestration_run_id IN (OLD.orchestration_run_id, NEW.orchestration_run_id) AND status <> 'RUNNING')
BEGIN SELECT RAISE(ABORT, 'Terminal orchestration evidence is immutable'); END;
CREATE TRIGGER trg_orchestration_steps_immutable_delete
BEFORE DELETE ON orchestration_steps
WHEN EXISTS (SELECT 1 FROM orchestration_runs WHERE orchestration_run_id = OLD.orchestration_run_id AND status <> 'RUNNING')
BEGIN SELECT RAISE(ABORT, 'Terminal orchestration evidence is immutable'); END;

CREATE TRIGGER trg_orchestration_dependencies_immutable_insert
BEFORE INSERT ON orchestration_step_dependencies
WHEN EXISTS (SELECT 1 FROM orchestration_runs WHERE orchestration_run_id = NEW.orchestration_run_id AND status <> 'RUNNING')
BEGIN SELECT RAISE(ABORT, 'Terminal orchestration evidence is immutable'); END;
CREATE TRIGGER trg_orchestration_dependencies_immutable_update
BEFORE UPDATE ON orchestration_step_dependencies
WHEN EXISTS (SELECT 1 FROM orchestration_runs WHERE orchestration_run_id IN (OLD.orchestration_run_id, NEW.orchestration_run_id) AND status <> 'RUNNING')
BEGIN SELECT RAISE(ABORT, 'Terminal orchestration evidence is immutable'); END;
CREATE TRIGGER trg_orchestration_dependencies_immutable_delete
BEFORE DELETE ON orchestration_step_dependencies
WHEN EXISTS (SELECT 1 FROM orchestration_runs WHERE orchestration_run_id = OLD.orchestration_run_id AND status <> 'RUNNING')
BEGIN SELECT RAISE(ABORT, 'Terminal orchestration evidence is immutable'); END;

CREATE TRIGGER trg_orchestration_inputs_immutable_insert
BEFORE INSERT ON orchestration_inputs
WHEN EXISTS (SELECT 1 FROM orchestration_runs WHERE orchestration_run_id = NEW.orchestration_run_id AND status <> 'RUNNING')
BEGIN SELECT RAISE(ABORT, 'Terminal orchestration evidence is immutable'); END;
CREATE TRIGGER trg_orchestration_inputs_immutable_update
BEFORE UPDATE ON orchestration_inputs
WHEN EXISTS (SELECT 1 FROM orchestration_runs WHERE orchestration_run_id IN (OLD.orchestration_run_id, NEW.orchestration_run_id) AND status <> 'RUNNING')
BEGIN SELECT RAISE(ABORT, 'Terminal orchestration evidence is immutable'); END;
CREATE TRIGGER trg_orchestration_inputs_immutable_delete
BEFORE DELETE ON orchestration_inputs
WHEN EXISTS (SELECT 1 FROM orchestration_runs WHERE orchestration_run_id = OLD.orchestration_run_id AND status <> 'RUNNING')
BEGIN SELECT RAISE(ABORT, 'Terminal orchestration evidence is immutable'); END;

CREATE TRIGGER trg_orchestration_controls_immutable_insert
BEFORE INSERT ON orchestration_controls
WHEN EXISTS (SELECT 1 FROM orchestration_runs WHERE orchestration_run_id = NEW.orchestration_run_id AND status <> 'RUNNING')
BEGIN SELECT RAISE(ABORT, 'Terminal orchestration evidence is immutable'); END;
CREATE TRIGGER trg_orchestration_controls_immutable_update
BEFORE UPDATE ON orchestration_controls
WHEN EXISTS (SELECT 1 FROM orchestration_runs WHERE orchestration_run_id IN (OLD.orchestration_run_id, NEW.orchestration_run_id) AND status <> 'RUNNING')
BEGIN SELECT RAISE(ABORT, 'Terminal orchestration evidence is immutable'); END;
CREATE TRIGGER trg_orchestration_controls_immutable_delete
BEFORE DELETE ON orchestration_controls
WHEN EXISTS (SELECT 1 FROM orchestration_runs WHERE orchestration_run_id = OLD.orchestration_run_id AND status <> 'RUNNING')
BEGIN SELECT RAISE(ABORT, 'Terminal orchestration evidence is immutable'); END;

COMMIT;
