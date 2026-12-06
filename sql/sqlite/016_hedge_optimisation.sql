PRAGMA foreign_keys = ON;
BEGIN IMMEDIATE;

CREATE TABLE hedge_optimisation_run_summary (
    hedge_optimisation_run_id TEXT PRIMARY KEY CHECK (length(trim(hedge_optimisation_run_id)) > 0),
    requested_parametric_run_id TEXT NOT NULL,
    parametric_run_id TEXT REFERENCES parametric_risk_run_summary(parametric_run_id),
    valuation_run_id TEXT REFERENCES valuation_runs(run_id),
    exposure_run_id TEXT REFERENCES exposure_run_summary(run_id),
    replay_run_id TEXT REFERENCES pnl_run_summary(run_id),
    historical_risk_run_id TEXT REFERENCES historical_risk_run_summary(run_id),
    portfolio_id TEXT,
    valuation_date TEXT,
    monitoring_cutoff_utc TEXT NOT NULL,
    configuration_hash TEXT NOT NULL CHECK (length(configuration_hash) = 64),
    configuration_snapshot TEXT NOT NULL,
    universe_hash TEXT,
    universe_snapshot TEXT,
    mandate_hash TEXT,
    mandate_snapshot TEXT,
    execution_identity TEXT,
    rerun_version INTEGER NOT NULL CHECK (rerun_version >= 0),
    rerun_reason TEXT,
    coverage_status TEXT CHECK (coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED',
        'UNSUPPORTED_ACTIVE', 'EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE', 'BLOCKED')),
    coverage_label TEXT CHECK (coverage_label IN ('FULL_MEASURED_PORTFOLIO', 'MEASURED_SUBSET_ONLY')),
    eligible_count INTEGER NOT NULL DEFAULT 0 CHECK (eligible_count >= 0),
    position_count INTEGER NOT NULL DEFAULT 0 CHECK (position_count >= 0),
    universe_count INTEGER NOT NULL DEFAULT 0 CHECK (universe_count >= 0),
    cost_budget_present INTEGER CHECK (cost_budget_present IN (0, 1)),
    run_status TEXT NOT NULL CHECK (run_status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    started_at TEXT NOT NULL,
    completed_at TEXT,
    CHECK (rerun_version = 0 OR (rerun_reason IS NOT NULL AND length(trim(rerun_reason)) > 0)),
    CHECK (parametric_run_id IS NULL OR parametric_run_id = requested_parametric_run_id),
    CHECK ((run_status = 'RUNNING' AND completed_at IS NULL)
        OR (run_status = 'FAILED' AND completed_at IS NOT NULL)
        OR (run_status = 'SUCCESS' AND completed_at IS NOT NULL
            AND parametric_run_id IS NOT NULL AND valuation_run_id IS NOT NULL
            AND valuation_run_id = exposure_run_id AND valuation_run_id = replay_run_id
            AND valuation_run_id = historical_risk_run_id AND execution_identity IS NOT NULL
            AND universe_hash IS NOT NULL AND mandate_hash IS NOT NULL AND eligible_count > 0
            AND cost_budget_present IS NOT NULL
            AND ((coverage_status = 'FULLY_MEASURED' AND coverage_label = 'FULL_MEASURED_PORTFOLIO')
                OR (coverage_status = 'PARTIALLY_MEASURED' AND coverage_label = 'MEASURED_SUBSET_ONLY')))),
    FOREIGN KEY (parametric_run_id, replay_run_id)
        REFERENCES parametric_risk_run_summary(parametric_run_id, replay_run_id),
    FOREIGN KEY (parametric_run_id, historical_risk_run_id)
        REFERENCES parametric_risk_run_summary(parametric_run_id, historical_risk_run_id)
);

CREATE UNIQUE INDEX idx_hedge_optimisation_execution
ON hedge_optimisation_run_summary(execution_identity, rerun_version)
WHERE run_status IN ('RUNNING', 'SUCCESS') AND execution_identity IS NOT NULL;

CREATE TABLE hedge_optimisation_inputs (
    hedge_optimisation_run_id TEXT NOT NULL REFERENCES hedge_optimisation_run_summary,
    dataset_name TEXT NOT NULL,
    source_run_id TEXT,
    selection_scope TEXT,
    record_count INTEGER,
    content_fingerprint TEXT,
    presence_status TEXT NOT NULL CHECK (presence_status IN ('PRESENT', 'MISSING', 'NOT_EVALUATED', 'NOT_REQUIRED')),
    status_reason TEXT,
    PRIMARY KEY (hedge_optimisation_run_id, dataset_name),
    CHECK ((presence_status = 'PRESENT' AND record_count IS NOT NULL AND record_count >= 0
            AND content_fingerprint IS NOT NULL AND length(content_fingerprint) = 64 AND status_reason IS NULL)
        OR (presence_status <> 'PRESENT' AND record_count IS NULL AND content_fingerprint IS NULL
            AND status_reason IS NOT NULL AND length(trim(status_reason)) > 0))
);

CREATE TABLE hedge_optimisation_issues (
    hedge_optimisation_run_id TEXT NOT NULL REFERENCES hedge_optimisation_run_summary,
    issue_id INTEGER NOT NULL,
    issue_code TEXT NOT NULL,
    evidence TEXT NOT NULL,
    PRIMARY KEY (hedge_optimisation_run_id, issue_id)
);

CREATE TABLE hedge_optimisation_solver_run (
    hedge_optimisation_run_id TEXT PRIMARY KEY REFERENCES hedge_optimisation_run_summary,
    solver_status TEXT NOT NULL,
    package_version TEXT,
    highs_version TEXT,
    python_version TEXT,
    platform TEXT,
    architecture TEXT,
    binary_fingerprint TEXT,
    options_json TEXT,
    evidence TEXT NOT NULL
);

CREATE TABLE hedge_optimisation_solver_steps (
    hedge_optimisation_run_id TEXT NOT NULL REFERENCES hedge_optimisation_run_summary,
    step_index INTEGER NOT NULL CHECK (step_index > 0),
    step_name TEXT NOT NULL,
    instrument_id TEXT,
    solver_status TEXT NOT NULL,
    objective_value REAL,
    independently_computed_value REAL,
    model_fingerprint TEXT,
    solution_fingerprint TEXT,
    evidence TEXT NOT NULL,
    PRIMARY KEY (hedge_optimisation_run_id, step_index)
);

CREATE TABLE hedge_optimisation_instruments (
    hedge_optimisation_run_id TEXT NOT NULL REFERENCES hedge_optimisation_run_summary,
    instrument_id TEXT NOT NULL,
    coverage_label TEXT NOT NULL CHECK (coverage_label IN ('FULL_MEASURED_PORTFOLIO', 'MEASURED_SUBSET_ONLY')),
    instrument_json TEXT NOT NULL,
    eligibility TEXT NOT NULL CHECK (eligibility IN ('ELIGIBLE', 'INACTIVE', 'ZERO_MEASURED_EXPOSURE')),
    reason TEXT NOT NULL,
    PRIMARY KEY (hedge_optimisation_run_id, instrument_id),
    FOREIGN KEY (hedge_optimisation_run_id, coverage_label)
        REFERENCES hedge_optimisation_coverage(hedge_optimisation_run_id, coverage_label)
);

CREATE TABLE hedge_optimisation_coverage (
    hedge_optimisation_run_id TEXT PRIMARY KEY REFERENCES hedge_optimisation_run_summary,
    physical_coverage TEXT NOT NULL CHECK (physical_coverage = 'KNOWN_COMPLETE'),
    coverage_status TEXT NOT NULL CHECK (coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED')),
    coverage_label TEXT NOT NULL,
    member_contract_count INTEGER NOT NULL,
    active_risk_bearing_count INTEGER NOT NULL,
    valued_active_count INTEGER NOT NULL,
    unsupported_active_count INTEGER NOT NULL,
    blocked_active_count INTEGER NOT NULL,
    excluded_inactive_count INTEGER NOT NULL,
    out_of_scope_valued_count INTEGER NOT NULL,
    UNIQUE (hedge_optimisation_run_id, coverage_label),
    CHECK ((coverage_status = 'FULLY_MEASURED' AND coverage_label = 'FULL_MEASURED_PORTFOLIO'
            AND unsupported_active_count = 0)
        OR (coverage_status = 'PARTIALLY_MEASURED' AND coverage_label = 'MEASURED_SUBSET_ONLY'
            AND unsupported_active_count > 0)),
    CHECK (member_contract_count = active_risk_bearing_count + excluded_inactive_count
        AND active_risk_bearing_count = valued_active_count + unsupported_active_count + blocked_active_count
        AND valued_active_count > 0 AND blocked_active_count = 0 AND out_of_scope_valued_count = 0)
);

CREATE TABLE hedge_optimisation_positions (
    hedge_optimisation_run_id TEXT NOT NULL REFERENCES hedge_optimisation_run_summary,
    market_id TEXT NOT NULL,
    delivery_month TEXT NOT NULL,
    coverage_label TEXT NOT NULL,
    total_known_physical_mwh REAL NOT NULL,
    supported_valued_mwh REAL NOT NULL,
    unsupported_physical_mwh REAL NOT NULL,
    proposed_hedge_mwh REAL NOT NULL,
    post_total_physical_mwh REAL NOT NULL,
    post_measured_risk_mwh REAL NOT NULL,
    PRIMARY KEY (hedge_optimisation_run_id, market_id, delivery_month),
    FOREIGN KEY (hedge_optimisation_run_id, coverage_label)
        REFERENCES hedge_optimisation_coverage(hedge_optimisation_run_id, coverage_label)
);

CREATE TABLE hedge_optimisation_recommendations (
    hedge_optimisation_run_id TEXT NOT NULL,
    instrument_id TEXT NOT NULL,
    coverage_label TEXT NOT NULL,
    buy_mwh REAL NOT NULL CHECK (buy_mwh >= 0),
    sell_mwh REAL NOT NULL CHECK (sell_mwh >= 0),
    signed_mwh REAL NOT NULL,
    forward_price_eur_mwh REAL NOT NULL CHECK (forward_price_eur_mwh > 0),
    fx_chf_per_eur REAL NOT NULL CHECK (fx_chf_per_eur > 0),
    transaction_cost_chf REAL NOT NULL CHECK (transaction_cost_chf >= 0),
    PRIMARY KEY (hedge_optimisation_run_id, instrument_id),
    FOREIGN KEY (hedge_optimisation_run_id, instrument_id)
        REFERENCES hedge_optimisation_instruments(hedge_optimisation_run_id, instrument_id),
    FOREIGN KEY (hedge_optimisation_run_id, coverage_label)
        REFERENCES hedge_optimisation_coverage(hedge_optimisation_run_id, coverage_label),
    CHECK (buy_mwh = 0 OR sell_mwh = 0)
);

CREATE TABLE hedge_optimisation_scenarios (
    hedge_optimisation_run_id TEXT NOT NULL REFERENCES hedge_optimisation_run_summary,
    scenario_index INTEGER NOT NULL,
    scenario_date TEXT NOT NULL,
    coverage_label TEXT NOT NULL,
    pre_eur REAL NOT NULL, hedge_eur REAL NOT NULL, post_eur REAL NOT NULL,
    pre_chf REAL NOT NULL, hedge_chf REAL NOT NULL, post_chf REAL NOT NULL,
    excess_variable REAL NOT NULL CHECK (excess_variable >= 0),
    epigraph_slack REAL NOT NULL,
    PRIMARY KEY (hedge_optimisation_run_id, scenario_index),
    FOREIGN KEY (hedge_optimisation_run_id, coverage_label)
        REFERENCES hedge_optimisation_coverage(hedge_optimisation_run_id, coverage_label)
);

CREATE TABLE hedge_optimisation_factor_exposure (
    hedge_optimisation_run_id TEXT NOT NULL REFERENCES hedge_optimisation_run_summary,
    factor_id TEXT NOT NULL,
    factor_ordinal INTEGER NOT NULL CHECK (factor_ordinal BETWEEN 1 AND 97),
    coverage_label TEXT NOT NULL,
    pre_mwh REAL, hedge_mwh REAL, post_mwh REAL,
    pre_eur REAL NOT NULL, hedge_eur REAL NOT NULL, post_eur REAL NOT NULL,
    pre_chf REAL NOT NULL, hedge_chf REAL NOT NULL, post_chf REAL NOT NULL,
    PRIMARY KEY (hedge_optimisation_run_id, factor_id),
    UNIQUE (hedge_optimisation_run_id, factor_ordinal),
    FOREIGN KEY (hedge_optimisation_run_id, coverage_label)
        REFERENCES hedge_optimisation_coverage(hedge_optimisation_run_id, coverage_label),
    CHECK ((factor_id = 'EUR_CHF' AND pre_mwh IS NULL AND hedge_mwh IS NULL AND post_mwh IS NULL
            AND pre_eur = 0 AND hedge_eur = 0 AND post_eur = 0)
        OR (factor_id <> 'EUR_CHF' AND pre_mwh IS NOT NULL AND hedge_mwh IS NOT NULL AND post_mwh IS NOT NULL))
);

CREATE TABLE hedge_optimisation_risk (
    hedge_optimisation_run_id TEXT NOT NULL REFERENCES hedge_optimisation_run_summary,
    currency TEXT NOT NULL CHECK (currency IN ('EUR', 'CHF')),
    confidence_bps INTEGER NOT NULL CHECK (confidence_bps IN (9500, 9900)),
    coverage_label TEXT NOT NULL,
    pre_var REAL NOT NULL, pre_es REAL NOT NULL,
    post_var REAL NOT NULL, post_es REAL NOT NULL,
    PRIMARY KEY (hedge_optimisation_run_id, currency, confidence_bps),
    FOREIGN KEY (hedge_optimisation_run_id, coverage_label)
        REFERENCES hedge_optimisation_coverage(hedge_optimisation_run_id, coverage_label)
);

CREATE TABLE hedge_optimisation_constraints (
    hedge_optimisation_run_id TEXT NOT NULL REFERENCES hedge_optimisation_run_summary,
    constraint_id TEXT NOT NULL,
    coverage_label TEXT NOT NULL,
    constraint_type TEXT NOT NULL CHECK (constraint_type IN ('VARIABLE_BOUND', 'LINEAR_CONSTRAINT')),
    unit TEXT NOT NULL CHECK (unit IN ('MWh', 'CHF')),
    bound_value REAL NOT NULL,
    observed_value REAL NOT NULL,
    slack REAL NOT NULL,
    PRIMARY KEY (hedge_optimisation_run_id, constraint_id),
    FOREIGN KEY (hedge_optimisation_run_id, coverage_label)
        REFERENCES hedge_optimisation_coverage(hedge_optimisation_run_id, coverage_label)
);

CREATE TABLE hedge_optimisation_controls (
    hedge_optimisation_run_id TEXT NOT NULL REFERENCES hedge_optimisation_run_summary,
    control_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL', 'NOT_EVALUATED')),
    evidence TEXT NOT NULL,
    PRIMARY KEY (hedge_optimisation_run_id, control_name)
);

CREATE TRIGGER hedge_run_initial BEFORE INSERT ON hedge_optimisation_run_summary
WHEN NEW.run_status <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'hedge run must start in RUNNING state'); END;
CREATE TRIGGER hedge_run_immutable_update BEFORE UPDATE ON hedge_optimisation_run_summary
WHEN OLD.run_status <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed hedge run is immutable'); END;
CREATE TRIGGER hedge_run_immutable_delete BEFORE DELETE ON hedge_optimisation_run_summary
WHEN OLD.run_status <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed hedge run is immutable'); END;

CREATE TRIGGER hedge_inputs_insert BEFORE INSERT ON hedge_optimisation_inputs WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=NEW.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge evidence is immutable'); END;
CREATE TRIGGER hedge_inputs_update BEFORE UPDATE ON hedge_optimisation_inputs WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge evidence is immutable'); END;
CREATE TRIGGER hedge_inputs_delete BEFORE DELETE ON hedge_optimisation_inputs WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge evidence is immutable'); END;
CREATE TRIGGER hedge_issues_insert BEFORE INSERT ON hedge_optimisation_issues WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=NEW.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge evidence is immutable'); END;
CREATE TRIGGER hedge_issues_update BEFORE UPDATE ON hedge_optimisation_issues WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge evidence is immutable'); END;
CREATE TRIGGER hedge_issues_delete BEFORE DELETE ON hedge_optimisation_issues WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge evidence is immutable'); END;
CREATE TRIGGER hedge_solver_insert BEFORE INSERT ON hedge_optimisation_solver_run WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=NEW.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge evidence is immutable'); END;
CREATE TRIGGER hedge_solver_update BEFORE UPDATE ON hedge_optimisation_solver_run WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge evidence is immutable'); END;
CREATE TRIGGER hedge_solver_delete BEFORE DELETE ON hedge_optimisation_solver_run WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge evidence is immutable'); END;
CREATE TRIGGER hedge_steps_insert BEFORE INSERT ON hedge_optimisation_solver_steps WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=NEW.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge evidence is immutable'); END;
CREATE TRIGGER hedge_steps_update BEFORE UPDATE ON hedge_optimisation_solver_steps WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge evidence is immutable'); END;
CREATE TRIGGER hedge_steps_delete BEFORE DELETE ON hedge_optimisation_solver_steps WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge evidence is immutable'); END;
CREATE TRIGGER hedge_instruments_insert BEFORE INSERT ON hedge_optimisation_instruments WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=NEW.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_instruments_update BEFORE UPDATE ON hedge_optimisation_instruments WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_instruments_delete BEFORE DELETE ON hedge_optimisation_instruments WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_coverage_insert BEFORE INSERT ON hedge_optimisation_coverage WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=NEW.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_coverage_update BEFORE UPDATE ON hedge_optimisation_coverage WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_coverage_delete BEFORE DELETE ON hedge_optimisation_coverage WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_positions_insert BEFORE INSERT ON hedge_optimisation_positions WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=NEW.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_positions_update BEFORE UPDATE ON hedge_optimisation_positions WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_positions_delete BEFORE DELETE ON hedge_optimisation_positions WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_recommendations_insert BEFORE INSERT ON hedge_optimisation_recommendations WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=NEW.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_recommendations_update BEFORE UPDATE ON hedge_optimisation_recommendations WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_recommendations_delete BEFORE DELETE ON hedge_optimisation_recommendations WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_scenarios_insert BEFORE INSERT ON hedge_optimisation_scenarios WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=NEW.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_scenarios_update BEFORE UPDATE ON hedge_optimisation_scenarios WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_scenarios_delete BEFORE DELETE ON hedge_optimisation_scenarios WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_factors_insert BEFORE INSERT ON hedge_optimisation_factor_exposure WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=NEW.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_factors_update BEFORE UPDATE ON hedge_optimisation_factor_exposure WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_factors_delete BEFORE DELETE ON hedge_optimisation_factor_exposure WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_risk_insert BEFORE INSERT ON hedge_optimisation_risk WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=NEW.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_risk_update BEFORE UPDATE ON hedge_optimisation_risk WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_risk_delete BEFORE DELETE ON hedge_optimisation_risk WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_constraints_insert BEFORE INSERT ON hedge_optimisation_constraints WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=NEW.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_constraints_update BEFORE UPDATE ON hedge_optimisation_constraints WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_constraints_delete BEFORE DELETE ON hedge_optimisation_constraints WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge output is immutable'); END;
CREATE TRIGGER hedge_controls_insert BEFORE INSERT ON hedge_optimisation_controls WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=NEW.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge evidence is immutable'); END;
CREATE TRIGGER hedge_controls_update BEFORE UPDATE ON hedge_optimisation_controls WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge evidence is immutable'); END;
CREATE TRIGGER hedge_controls_delete BEFORE DELETE ON hedge_optimisation_controls WHEN (SELECT run_status FROM hedge_optimisation_run_summary WHERE hedge_optimisation_run_id=OLD.hedge_optimisation_run_id) <> 'RUNNING' BEGIN SELECT RAISE(ABORT, 'completed hedge evidence is immutable'); END;

CREATE TRIGGER hedge_inputs_run_key BEFORE UPDATE OF hedge_optimisation_run_id ON hedge_optimisation_inputs WHEN NEW.hedge_optimisation_run_id <> OLD.hedge_optimisation_run_id BEGIN SELECT RAISE(ABORT, 'hedge run keys are immutable'); END;
CREATE TRIGGER hedge_issues_run_key BEFORE UPDATE OF hedge_optimisation_run_id ON hedge_optimisation_issues WHEN NEW.hedge_optimisation_run_id <> OLD.hedge_optimisation_run_id BEGIN SELECT RAISE(ABORT, 'hedge run keys are immutable'); END;
CREATE TRIGGER hedge_solver_run_key BEFORE UPDATE OF hedge_optimisation_run_id ON hedge_optimisation_solver_run WHEN NEW.hedge_optimisation_run_id <> OLD.hedge_optimisation_run_id BEGIN SELECT RAISE(ABORT, 'hedge run keys are immutable'); END;
CREATE TRIGGER hedge_steps_run_key BEFORE UPDATE OF hedge_optimisation_run_id ON hedge_optimisation_solver_steps WHEN NEW.hedge_optimisation_run_id <> OLD.hedge_optimisation_run_id BEGIN SELECT RAISE(ABORT, 'hedge run keys are immutable'); END;
CREATE TRIGGER hedge_instruments_run_key BEFORE UPDATE OF hedge_optimisation_run_id ON hedge_optimisation_instruments WHEN NEW.hedge_optimisation_run_id <> OLD.hedge_optimisation_run_id BEGIN SELECT RAISE(ABORT, 'hedge run keys are immutable'); END;
CREATE TRIGGER hedge_coverage_run_key BEFORE UPDATE OF hedge_optimisation_run_id ON hedge_optimisation_coverage WHEN NEW.hedge_optimisation_run_id <> OLD.hedge_optimisation_run_id BEGIN SELECT RAISE(ABORT, 'hedge run keys are immutable'); END;
CREATE TRIGGER hedge_positions_run_key BEFORE UPDATE OF hedge_optimisation_run_id ON hedge_optimisation_positions WHEN NEW.hedge_optimisation_run_id <> OLD.hedge_optimisation_run_id BEGIN SELECT RAISE(ABORT, 'hedge run keys are immutable'); END;
CREATE TRIGGER hedge_recommendations_run_key BEFORE UPDATE OF hedge_optimisation_run_id ON hedge_optimisation_recommendations WHEN NEW.hedge_optimisation_run_id <> OLD.hedge_optimisation_run_id BEGIN SELECT RAISE(ABORT, 'hedge run keys are immutable'); END;
CREATE TRIGGER hedge_scenarios_run_key BEFORE UPDATE OF hedge_optimisation_run_id ON hedge_optimisation_scenarios WHEN NEW.hedge_optimisation_run_id <> OLD.hedge_optimisation_run_id BEGIN SELECT RAISE(ABORT, 'hedge run keys are immutable'); END;
CREATE TRIGGER hedge_factors_run_key BEFORE UPDATE OF hedge_optimisation_run_id ON hedge_optimisation_factor_exposure WHEN NEW.hedge_optimisation_run_id <> OLD.hedge_optimisation_run_id BEGIN SELECT RAISE(ABORT, 'hedge run keys are immutable'); END;
CREATE TRIGGER hedge_risk_run_key BEFORE UPDATE OF hedge_optimisation_run_id ON hedge_optimisation_risk WHEN NEW.hedge_optimisation_run_id <> OLD.hedge_optimisation_run_id BEGIN SELECT RAISE(ABORT, 'hedge run keys are immutable'); END;
CREATE TRIGGER hedge_constraints_run_key BEFORE UPDATE OF hedge_optimisation_run_id ON hedge_optimisation_constraints WHEN NEW.hedge_optimisation_run_id <> OLD.hedge_optimisation_run_id BEGIN SELECT RAISE(ABORT, 'hedge run keys are immutable'); END;
CREATE TRIGGER hedge_controls_run_key BEFORE UPDATE OF hedge_optimisation_run_id ON hedge_optimisation_controls WHEN NEW.hedge_optimisation_run_id <> OLD.hedge_optimisation_run_id BEGIN SELECT RAISE(ABORT, 'hedge run keys are immutable'); END;

CREATE TRIGGER hedge_scenario_lineage BEFORE INSERT ON hedge_optimisation_scenarios
WHEN NOT EXISTS (
    SELECT 1 FROM hedge_optimisation_run_summary r JOIN pnl_scenarios s ON s.run_id = r.replay_run_id
    WHERE r.hedge_optimisation_run_id = NEW.hedge_optimisation_run_id
      AND s.scenario_index = NEW.scenario_index AND s.scenario_date = NEW.scenario_date
)
BEGIN SELECT RAISE(ABORT, 'hedge scenario does not match replay lineage'); END;

CREATE TRIGGER hedge_factor_lineage BEFORE INSERT ON hedge_optimisation_factor_exposure
WHEN NOT EXISTS (
    SELECT 1 FROM hedge_optimisation_run_summary r JOIN parametric_risk_factors f ON f.parametric_run_id = r.parametric_run_id
    WHERE r.hedge_optimisation_run_id = NEW.hedge_optimisation_run_id
      AND f.factor_id = NEW.factor_id AND f.factor_ordinal = NEW.factor_ordinal
)
BEGIN SELECT RAISE(ABORT, 'hedge factor does not match parametric lineage'); END;

CREATE TRIGGER hedge_run_success BEFORE UPDATE OF run_status ON hedge_optimisation_run_summary
WHEN NEW.run_status = 'SUCCESS'
BEGIN
    SELECT CASE WHEN
      (SELECT COUNT(*) FROM hedge_optimisation_inputs WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id) <> 42
      OR EXISTS (SELECT 1 FROM hedge_optimisation_inputs WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id AND presence_status <> 'PRESENT')
      OR (SELECT COUNT(*) FROM hedge_optimisation_controls WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id AND status = 'PASS') <> 16
      OR (SELECT COUNT(*) FROM hedge_optimisation_controls WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id) <> 16
      OR (SELECT COUNT(*) FROM hedge_optimisation_solver_run WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id AND solver_status = 'OPTIMAL') <> 1
      OR (SELECT COUNT(*) FROM hedge_optimisation_solver_steps WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id AND solver_status = 'OPTIMAL') <> 3 + NEW.eligible_count
      OR (SELECT COUNT(*) FROM hedge_optimisation_solver_steps WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id) <> 3 + NEW.eligible_count
      OR (SELECT COUNT(*) FROM hedge_optimisation_coverage WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id) <> 1
      OR NOT EXISTS (SELECT 1 FROM hedge_optimisation_coverage c WHERE c.hedge_optimisation_run_id = NEW.hedge_optimisation_run_id
          AND c.coverage_status = NEW.coverage_status AND c.coverage_label = NEW.coverage_label)
      OR (SELECT COUNT(*) FROM hedge_optimisation_instruments WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id) <> NEW.universe_count
      OR (SELECT COUNT(*) FROM hedge_optimisation_instruments WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id AND eligibility = 'ELIGIBLE') <> NEW.eligible_count
      OR (SELECT COUNT(*) FROM hedge_optimisation_positions WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id) <> NEW.position_count
      OR (SELECT COUNT(*) FROM hedge_optimisation_recommendations WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id) <> NEW.eligible_count
      OR (SELECT COUNT(*) FROM hedge_optimisation_scenarios WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id) <> 782
      OR (SELECT COUNT(*) FROM hedge_optimisation_factor_exposure WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id) <> 97
      OR (SELECT COUNT(*) FROM hedge_optimisation_risk WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id) <> 4
      OR (SELECT COUNT(*) FROM hedge_optimisation_constraints WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id) <> 5 * NEW.eligible_count + 3 + NEW.cost_budget_present
      OR EXISTS (SELECT 1 FROM hedge_optimisation_issues WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id)
    THEN RAISE(ABORT, 'hedge successful output does not reconcile') END;
END;

CREATE TRIGGER hedge_run_failed BEFORE UPDATE OF run_status ON hedge_optimisation_run_summary
WHEN NEW.run_status = 'FAILED'
BEGIN
    SELECT CASE WHEN
      (SELECT COUNT(*) FROM hedge_optimisation_inputs WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id) <> 42
      OR (SELECT COUNT(*) FROM hedge_optimisation_controls WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id) <> 16
      OR NOT EXISTS (SELECT 1 FROM hedge_optimisation_controls WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id AND status = 'FAIL')
      OR (SELECT COUNT(*) FROM hedge_optimisation_solver_run WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id) <> 1
      OR EXISTS (SELECT 1 FROM hedge_optimisation_instruments WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id)
      OR EXISTS (SELECT 1 FROM hedge_optimisation_coverage WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id)
      OR EXISTS (SELECT 1 FROM hedge_optimisation_positions WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id)
      OR EXISTS (SELECT 1 FROM hedge_optimisation_recommendations WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id)
      OR EXISTS (SELECT 1 FROM hedge_optimisation_scenarios WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id)
      OR EXISTS (SELECT 1 FROM hedge_optimisation_factor_exposure WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id)
      OR EXISTS (SELECT 1 FROM hedge_optimisation_risk WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id)
      OR EXISTS (SELECT 1 FROM hedge_optimisation_constraints WHERE hedge_optimisation_run_id = NEW.hedge_optimisation_run_id)
    THEN RAISE(ABORT, 'hedge failed output does not reconcile') END;
END;

CREATE VIEW hedge_optimisation_recommendations_reporting AS
SELECT r.* FROM hedge_optimisation_recommendations r
JOIN hedge_optimisation_run_summary s USING (hedge_optimisation_run_id) WHERE s.run_status = 'SUCCESS';
CREATE VIEW hedge_optimisation_positions_reporting AS
SELECT p.* FROM hedge_optimisation_positions p
JOIN hedge_optimisation_run_summary s USING (hedge_optimisation_run_id) WHERE s.run_status = 'SUCCESS';
CREATE VIEW hedge_optimisation_risk_reporting AS
SELECT r.*, r.post_var-r.pre_var AS var_change, r.post_es-r.pre_es AS es_change,
  'NOT_CALCULATED' AS post_parametric_risk, 'NOT_CALCULATED' AS post_monte_carlo_risk,
  'NOT_CALCULATED' AS post_stress_loss, 'NOT_CALCULATED' AS post_limit_compliance
FROM hedge_optimisation_risk r
JOIN hedge_optimisation_run_summary s USING (hedge_optimisation_run_id) WHERE s.run_status = 'SUCCESS';
CREATE VIEW hedge_optimisation_factor_reporting AS
SELECT f.*, CASE WHEN ABS(f.post_eur) > ABS(f.pre_eur) THEN 1 ELSE 0 END AS eur_absolute_exposure_increased,
  CASE WHEN ABS(f.post_chf) > ABS(f.pre_chf) THEN 1 ELSE 0 END AS chf_absolute_exposure_increased
FROM hedge_optimisation_factor_exposure f
JOIN hedge_optimisation_run_summary s USING (hedge_optimisation_run_id) WHERE s.run_status = 'SUCCESS';
CREATE VIEW hedge_optimisation_coverage_reporting AS
SELECT c.* FROM hedge_optimisation_coverage c
JOIN hedge_optimisation_run_summary s USING (hedge_optimisation_run_id) WHERE s.run_status = 'SUCCESS';
CREATE VIEW hedge_optimisation_run_reconciliation AS
WITH counts AS (
  SELECT s.*,
    (SELECT COUNT(*) FROM hedge_optimisation_inputs i WHERE i.hedge_optimisation_run_id = s.hedge_optimisation_run_id) AS input_count,
    (SELECT COUNT(*) FROM hedge_optimisation_controls c WHERE c.hedge_optimisation_run_id = s.hedge_optimisation_run_id) AS control_count,
    (SELECT COUNT(*) FROM hedge_optimisation_solver_run x WHERE x.hedge_optimisation_run_id = s.hedge_optimisation_run_id) AS solver_run_count,
    (SELECT COUNT(*) FROM hedge_optimisation_solver_steps x WHERE x.hedge_optimisation_run_id = s.hedge_optimisation_run_id) AS solver_step_count,
    (SELECT COUNT(*) FROM hedge_optimisation_issues x WHERE x.hedge_optimisation_run_id = s.hedge_optimisation_run_id) AS issue_count,
    (SELECT COUNT(*) FROM hedge_optimisation_coverage x WHERE x.hedge_optimisation_run_id = s.hedge_optimisation_run_id) AS coverage_count,
    (SELECT COUNT(*) FROM hedge_optimisation_instruments x WHERE x.hedge_optimisation_run_id = s.hedge_optimisation_run_id) AS instrument_count,
    (SELECT COUNT(*) FROM hedge_optimisation_positions x WHERE x.hedge_optimisation_run_id = s.hedge_optimisation_run_id) AS physical_position_count,
    (SELECT COUNT(*) FROM hedge_optimisation_recommendations x WHERE x.hedge_optimisation_run_id = s.hedge_optimisation_run_id) AS recommendation_count,
    (SELECT COUNT(*) FROM hedge_optimisation_scenarios x WHERE x.hedge_optimisation_run_id = s.hedge_optimisation_run_id) AS scenario_count,
    (SELECT COUNT(*) FROM hedge_optimisation_factor_exposure x WHERE x.hedge_optimisation_run_id = s.hedge_optimisation_run_id) AS factor_count,
    (SELECT COUNT(*) FROM hedge_optimisation_risk x WHERE x.hedge_optimisation_run_id = s.hedge_optimisation_run_id) AS risk_count,
    (SELECT COUNT(*) FROM hedge_optimisation_constraints x WHERE x.hedge_optimisation_run_id = s.hedge_optimisation_run_id) AS constraint_count
  FROM hedge_optimisation_run_summary s
)
SELECT counts.*, CASE
  WHEN input_count <> 42 OR control_count <> 16 OR solver_run_count <> 1 THEN 0
  WHEN run_status = 'SUCCESS' AND issue_count = 0 AND coverage_count = 1
    AND solver_step_count = 3 + eligible_count AND instrument_count = universe_count
    AND physical_position_count = position_count AND recommendation_count = eligible_count
    AND scenario_count = 782 AND factor_count = 97 AND risk_count = 4
    AND constraint_count = 5 * eligible_count + 3 + cost_budget_present THEN 1
  WHEN run_status = 'FAILED' AND coverage_count = 0 AND instrument_count = 0 AND physical_position_count = 0
    AND recommendation_count = 0 AND scenario_count = 0 AND factor_count = 0 AND risk_count = 0
    AND constraint_count = 0 THEN 1
  ELSE 0 END AS counts_reconcile
FROM counts;

COMMIT;
