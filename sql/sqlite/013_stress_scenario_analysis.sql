PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS stress_scenario_run_summary (
    stress_scenario_run_id TEXT PRIMARY KEY CHECK (length(trim(stress_scenario_run_id)) > 0),
    requested_parametric_run_id TEXT NOT NULL CHECK (length(trim(requested_parametric_run_id)) > 0),
    parametric_run_id TEXT REFERENCES parametric_risk_run_summary(parametric_run_id),
    valuation_run_id TEXT REFERENCES valuation_runs(run_id),
    exposure_run_id TEXT REFERENCES exposure_run_summary(run_id),
    replay_run_id TEXT REFERENCES pnl_run_summary(run_id),
    historical_risk_run_id TEXT REFERENCES historical_risk_run_summary(run_id),
    configuration_version TEXT NOT NULL CHECK (configuration_version = 'stage5g-1.0'),
    catalog_version TEXT NOT NULL CHECK (catalog_version = 'stage5g-synthetic-1.0'),
    configuration_hash TEXT NOT NULL CHECK (length(configuration_hash) = 64),
    configuration_snapshot TEXT NOT NULL,
    catalog_fingerprint TEXT CHECK (catalog_fingerprint IS NULL OR length(catalog_fingerprint) = 64),
    complete_run_fingerprint TEXT CHECK (
        complete_run_fingerprint IS NULL OR length(complete_run_fingerprint) = 64
    ),
    valuation_date TEXT NOT NULL,
    rerun_version INTEGER NOT NULL CHECK (rerun_version >= 0),
    rerun_reason TEXT,
    run_status TEXT NOT NULL CHECK (run_status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    coverage_status TEXT CHECK (coverage_status IN ('FULL', 'PARTIAL', 'FAILED')),
    started_at TEXT NOT NULL,
    completed_at TEXT,
    blocking_control_count INTEGER NOT NULL DEFAULT 0 CHECK (blocking_control_count >= 0),
    scenario_count INTEGER NOT NULL DEFAULT 0 CHECK (scenario_count >= 0),
    factor_shock_count INTEGER NOT NULL DEFAULT 0 CHECK (factor_shock_count >= 0),
    aggregation_group_count INTEGER NOT NULL DEFAULT 0 CHECK (aggregation_group_count >= 0),
    result_count INTEGER NOT NULL DEFAULT 0 CHECK (result_count >= 0),
    aggregation_reconciliation_count INTEGER NOT NULL DEFAULT 0
        CHECK (aggregation_reconciliation_count >= 0),
    is_reconciled INTEGER NOT NULL DEFAULT 0 CHECK (is_reconciled IN (0, 1)),
    CHECK (stress_scenario_run_id <> requested_parametric_run_id),
    CHECK (stress_scenario_run_id <> parametric_run_id),
    CHECK (stress_scenario_run_id <> valuation_run_id),
    CHECK (stress_scenario_run_id <> exposure_run_id),
    CHECK (stress_scenario_run_id <> replay_run_id),
    CHECK (stress_scenario_run_id <> historical_risk_run_id),
    CHECK (parametric_run_id IS NULL OR parametric_run_id = requested_parametric_run_id),
    CHECK (rerun_version = 0 OR (rerun_reason IS NOT NULL AND length(trim(rerun_reason)) > 0)),
    CHECK (
        (run_status = 'RUNNING' AND coverage_status IS NULL AND completed_at IS NULL
            AND is_reconciled = 0 AND scenario_count = 0 AND factor_shock_count = 0
            AND aggregation_group_count = 0 AND result_count = 0
            AND aggregation_reconciliation_count = 0)
        OR (run_status = 'FAILED' AND coverage_status = 'FAILED' AND completed_at IS NOT NULL
            AND blocking_control_count > 0 AND is_reconciled = 0 AND scenario_count = 0
            AND factor_shock_count = 0 AND aggregation_group_count = 0 AND result_count = 0
            AND aggregation_reconciliation_count = 0 AND catalog_fingerprint IS NULL
            AND complete_run_fingerprint IS NULL)
        OR (run_status = 'SUCCESS' AND coverage_status IN ('FULL', 'PARTIAL')
            AND completed_at IS NOT NULL AND blocking_control_count = 0 AND is_reconciled = 1
            AND parametric_run_id IS NOT NULL AND valuation_run_id IS NOT NULL
            AND exposure_run_id IS NOT NULL AND replay_run_id IS NOT NULL
            AND historical_risk_run_id IS NOT NULL AND scenario_count = 8
            AND factor_shock_count = 776 AND aggregation_group_count = 18
            AND result_count = 288 AND aggregation_reconciliation_count = 80
            AND catalog_fingerprint IS NOT NULL AND complete_run_fingerprint IS NOT NULL)
    ),
    UNIQUE (stress_scenario_run_id, parametric_run_id),
    FOREIGN KEY (parametric_run_id, replay_run_id)
        REFERENCES parametric_risk_run_summary(parametric_run_id, replay_run_id),
    FOREIGN KEY (parametric_run_id, historical_risk_run_id)
        REFERENCES parametric_risk_run_summary(parametric_run_id, historical_risk_run_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_stress_scenario_execution
ON stress_scenario_run_summary (requested_parametric_run_id, configuration_hash, rerun_version)
WHERE run_status IN ('RUNNING', 'SUCCESS');

CREATE TABLE IF NOT EXISTS stress_scenario_inputs (
    stress_scenario_run_id TEXT NOT NULL
        REFERENCES stress_scenario_run_summary(stress_scenario_run_id),
    dataset_name TEXT NOT NULL CHECK (dataset_name IN (
        'run_manifest', 'valuation_runs', 'valuation_run_summary', 'valuation_run_inputs',
        'validation_results', 'valuation_contract_results', 'valuation_delivery_results',
        'exposure_run_summary', 'contract_exposures', 'exposure_aggregations',
        'exposure_control_results', 'pnl_run_summary', 'pnl_run_inputs', 'pnl_scenarios',
        'contract_pnl_results', 'pnl_aggregations', 'pnl_control_results',
        'historical_risk_run_summary', 'historical_risk_inputs', 'historical_risk_group_coverage',
        'historical_risk_control_results', 'contracts', 'calendar', 'forward_curves', 'fx_rates', 'markets',
        'parametric_risk_run_summary', 'parametric_risk_inputs', 'parametric_risk_factors',
        'parametric_factor_covariance', 'parametric_risk_group_coverage', 'parametric_group_sensitivities',
        'parametric_var_es', 'parametric_interaction_scenarios', 'parametric_interaction_summary',
        'parametric_risk_control_results'
    )),
    source_run_id TEXT,
    selection_scope TEXT NOT NULL,
    source_version TEXT NOT NULL CHECK (source_version = 'stage5g-input-v1'),
    record_count INTEGER,
    content_fingerprint TEXT,
    presence_status TEXT NOT NULL CHECK (presence_status IN ('PRESENT', 'MISSING', 'NOT_EVALUATED')),
    status_reason TEXT,
    PRIMARY KEY (stress_scenario_run_id, dataset_name),
    CHECK (
        (presence_status = 'PRESENT' AND record_count IS NOT NULL AND record_count >= 0
            AND content_fingerprint IS NOT NULL AND length(content_fingerprint) = 64
            AND status_reason IS NULL)
        OR (presence_status IN ('MISSING', 'NOT_EVALUATED')
            AND record_count IS NULL AND content_fingerprint IS NULL AND status_reason IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS stress_scenario_definitions (
    stress_scenario_run_id TEXT NOT NULL,
    parametric_run_id TEXT NOT NULL,
    scenario_id TEXT NOT NULL CHECK (length(trim(scenario_id)) > 0),
    catalog_version TEXT NOT NULL CHECK (catalog_version = 'stage5g-synthetic-1.0'),
    description TEXT NOT NULL,
    profile TEXT NOT NULL CHECK (profile IN ('MARKET', 'RANK', 'SEASONAL')),
    definition_json TEXT NOT NULL,
    definition_fingerprint TEXT NOT NULL CHECK (length(definition_fingerprint) = 64),
    PRIMARY KEY (stress_scenario_run_id, scenario_id),
    UNIQUE (stress_scenario_run_id, scenario_id, parametric_run_id),
    FOREIGN KEY (stress_scenario_run_id, parametric_run_id)
        REFERENCES stress_scenario_run_summary(stress_scenario_run_id, parametric_run_id)
);

CREATE TABLE IF NOT EXISTS stress_scenario_factor_shocks (
    stress_scenario_run_id TEXT NOT NULL,
    scenario_id TEXT NOT NULL,
    parametric_run_id TEXT NOT NULL,
    factor_id TEXT NOT NULL,
    factor_ordinal INTEGER NOT NULL CHECK (factor_ordinal BETWEEN 1 AND 97),
    shock_return REAL NOT NULL CHECK (shock_return > -1
        AND shock_return = shock_return
        AND abs(shock_return) < 1.7976931348623157e308),
    PRIMARY KEY (stress_scenario_run_id, scenario_id, factor_id),
    UNIQUE (stress_scenario_run_id, scenario_id, factor_ordinal),
    FOREIGN KEY (stress_scenario_run_id, scenario_id, parametric_run_id)
        REFERENCES stress_scenario_definitions(
            stress_scenario_run_id, scenario_id, parametric_run_id
        ),
    FOREIGN KEY (parametric_run_id, factor_id)
        REFERENCES parametric_risk_factors(parametric_run_id, factor_id),
    FOREIGN KEY (parametric_run_id, factor_ordinal)
        REFERENCES parametric_risk_factors(parametric_run_id, factor_ordinal)
);

CREATE TABLE IF NOT EXISTS stress_scenario_group_coverage (
    stress_scenario_run_id TEXT NOT NULL,
    parametric_run_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL CHECK (aggregation_level IN (
        'PORTFOLIO', 'BOOK', 'COMMODITY', 'MARKET', 'DIRECTION', 'CONTRACT_STATUS'
    )),
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL CHECK (coverage_status IN (
        'FULLY_MEASURED', 'PARTIALLY_MEASURED', 'UNSUPPORTED_ACTIVE',
        'EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE'
    )),
    coverage_policy_version TEXT NOT NULL CHECK (coverage_policy_version = 'stage5c-coverage-1.0'),
    member_contract_count INTEGER NOT NULL CHECK (member_contract_count >= 0),
    active_risk_bearing_count INTEGER NOT NULL CHECK (active_risk_bearing_count >= 0),
    valued_active_count INTEGER NOT NULL CHECK (valued_active_count >= 0),
    unsupported_active_count INTEGER NOT NULL CHECK (unsupported_active_count >= 0),
    blocked_active_count INTEGER NOT NULL CHECK (blocked_active_count = 0),
    excluded_inactive_count INTEGER NOT NULL CHECK (excluded_inactive_count >= 0),
    out_of_scope_valued_count INTEGER NOT NULL CHECK (out_of_scope_valued_count >= 0),
    PRIMARY KEY (stress_scenario_run_id, aggregation_level, aggregation_key),
    UNIQUE (stress_scenario_run_id, aggregation_level, aggregation_key, coverage_status),
    FOREIGN KEY (stress_scenario_run_id, parametric_run_id)
        REFERENCES stress_scenario_run_summary(stress_scenario_run_id, parametric_run_id),
    FOREIGN KEY (parametric_run_id, aggregation_level, aggregation_key, coverage_status)
        REFERENCES parametric_risk_group_coverage(
            parametric_run_id, aggregation_level, aggregation_key, coverage_status
        ),
    CHECK (member_contract_count = active_risk_bearing_count + excluded_inactive_count),
    CHECK (active_risk_bearing_count = valued_active_count
        + unsupported_active_count + blocked_active_count),
    CHECK (
        (coverage_status = 'FULLY_MEASURED' AND active_risk_bearing_count > 0
            AND valued_active_count = active_risk_bearing_count
            AND unsupported_active_count = 0 AND out_of_scope_valued_count = 0)
        OR (coverage_status = 'PARTIALLY_MEASURED' AND valued_active_count > 0
            AND unsupported_active_count > 0 AND out_of_scope_valued_count = 0)
        OR (coverage_status = 'UNSUPPORTED_ACTIVE' AND valued_active_count = 0
            AND unsupported_active_count > 0 AND out_of_scope_valued_count = 0)
        OR (coverage_status = 'EXCLUDED_INACTIVE' AND active_risk_bearing_count = 0
            AND member_contract_count > 0 AND out_of_scope_valued_count = 0)
        OR (coverage_status = 'NO_ACTIVE_EXPOSURE' AND member_contract_count = 0
            AND active_risk_bearing_count = 0 AND out_of_scope_valued_count = 0)
    )
);

CREATE TABLE IF NOT EXISTS stress_scenario_pnl_results (
    stress_scenario_run_id TEXT NOT NULL,
    scenario_id TEXT NOT NULL,
    parametric_run_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL CHECK (coverage_status IN (
        'FULLY_MEASURED', 'PARTIALLY_MEASURED', 'UNSUPPORTED_ACTIVE',
        'EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE'
    )),
    currency TEXT NOT NULL CHECK (currency IN ('EUR', 'CHF')),
    base_exposure REAL,
    commodity_pnl REAL,
    fx_pnl REAL,
    commodity_fx_interaction_pnl REAL,
    stressed_pnl REAL,
    stress_loss REAL,
    result_fingerprint TEXT,
    PRIMARY KEY (
        stress_scenario_run_id, scenario_id, aggregation_level, aggregation_key, currency
    ),
    FOREIGN KEY (stress_scenario_run_id, scenario_id, parametric_run_id)
        REFERENCES stress_scenario_definitions(
            stress_scenario_run_id, scenario_id, parametric_run_id
        ),
    FOREIGN KEY (stress_scenario_run_id, aggregation_level, aggregation_key, coverage_status)
        REFERENCES stress_scenario_group_coverage(
            stress_scenario_run_id, aggregation_level, aggregation_key, coverage_status
        ),
    CHECK (
        (coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED')
            AND base_exposure IS NOT NULL AND commodity_pnl IS NOT NULL
            AND fx_pnl IS NOT NULL AND commodity_fx_interaction_pnl IS NOT NULL
            AND stressed_pnl IS NOT NULL AND stress_loss = -stressed_pnl
            AND result_fingerprint IS NOT NULL AND length(result_fingerprint) = 64)
        OR (coverage_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND base_exposure = 0 AND commodity_pnl = 0 AND fx_pnl = 0
            AND commodity_fx_interaction_pnl = 0 AND stressed_pnl = 0
            AND stress_loss = 0 AND result_fingerprint IS NOT NULL
            AND length(result_fingerprint) = 64)
        OR (coverage_status = 'UNSUPPORTED_ACTIVE'
            AND base_exposure IS NULL AND commodity_pnl IS NULL AND fx_pnl IS NULL
            AND commodity_fx_interaction_pnl IS NULL AND stressed_pnl IS NULL
            AND stress_loss IS NULL AND result_fingerprint IS NULL)
    ),
    CHECK (
        base_exposure IS NULL OR
        (base_exposure = base_exposure AND abs(base_exposure) < 1.7976931348623157e308)
    ),
    CHECK (
        stressed_pnl IS NULL OR
        (stressed_pnl = stressed_pnl AND abs(stressed_pnl) < 1.7976931348623157e308)
    )
    ,CHECK (
        commodity_pnl IS NULL OR
        (commodity_pnl = commodity_pnl AND abs(commodity_pnl) < 1.7976931348623157e308)
    )
    ,CHECK (
        fx_pnl IS NULL OR (fx_pnl = fx_pnl AND abs(fx_pnl) < 1.7976931348623157e308)
    )
    ,CHECK (
        commodity_fx_interaction_pnl IS NULL OR
        (commodity_fx_interaction_pnl = commodity_fx_interaction_pnl
            AND abs(commodity_fx_interaction_pnl) < 1.7976931348623157e308)
    )
    ,CHECK (
        stress_loss IS NULL OR
        (stress_loss = stress_loss AND abs(stress_loss) < 1.7976931348623157e308)
    )
);

CREATE TABLE IF NOT EXISTS stress_scenario_aggregation_reconciliation (
    stress_scenario_run_id TEXT NOT NULL
        REFERENCES stress_scenario_run_summary(stress_scenario_run_id),
    scenario_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL CHECK (aggregation_level IN (
        'BOOK', 'COMMODITY', 'MARKET', 'DIRECTION', 'CONTRACT_STATUS'
    )),
    currency TEXT NOT NULL CHECK (currency IN ('EUR', 'CHF')),
    reconciliation_status TEXT NOT NULL CHECK (reconciliation_status IN ('PASS', 'NOT_APPLICABLE')),
    included_child_count INTEGER NOT NULL CHECK (included_child_count >= 0),
    omitted_unsupported_child_count INTEGER NOT NULL CHECK (omitted_unsupported_child_count >= 0),
    parent_pnl REAL,
    child_pnl_sum REAL,
    absolute_residual REAL,
    tolerance REAL,
    PRIMARY KEY (stress_scenario_run_id, scenario_id, aggregation_level, currency),
    FOREIGN KEY (stress_scenario_run_id, scenario_id)
        REFERENCES stress_scenario_definitions(stress_scenario_run_id, scenario_id),
    CHECK (
        (reconciliation_status = 'PASS' AND included_child_count > 0
            AND parent_pnl IS NOT NULL AND child_pnl_sum IS NOT NULL
            AND absolute_residual IS NOT NULL AND absolute_residual >= 0
            AND tolerance IS NOT NULL AND tolerance > 0
            AND absolute_residual <= tolerance)
        OR (reconciliation_status = 'NOT_APPLICABLE' AND included_child_count = 0
            AND parent_pnl IS NULL AND child_pnl_sum IS NULL
            AND absolute_residual IS NULL AND tolerance IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS stress_scenario_control_results (
    stress_scenario_run_id TEXT NOT NULL
        REFERENCES stress_scenario_run_summary(stress_scenario_run_id),
    control_name TEXT NOT NULL CHECK (control_name IN (
        'source_run_eligibility', 'source_coverage_reconciliation',
        'input_provenance_integrity', 'factor_identity_reconciliation',
        'base_curve_mapping', 'scenario_definition_integrity', 'factor_shock_integrity',
        'group_sensitivity_reconciliation', 'group_coverage_reconciliation',
        'pnl_revaluation_reconciliation', 'commodity_fx_interaction_reconciliation',
        'aggregation_reconciliation', 'output_reconciliation'
    )),
    severity TEXT NOT NULL CHECK (severity = 'BLOCKING'),
    status TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL')),
    expected_value TEXT NOT NULL,
    observed_value TEXT NOT NULL,
    exception_message TEXT,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (stress_scenario_run_id, control_name),
    CHECK ((status = 'PASS' AND exception_message IS NULL)
        OR (status = 'FAIL' AND exception_message IS NOT NULL))
);

CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_starts_running
BEFORE INSERT ON stress_scenario_run_summary
WHEN NEW.run_status <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stress scenario runs must start in RUNNING state'); END;

CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_terminal
BEFORE UPDATE ON stress_scenario_run_summary
WHEN OLD.run_status IN ('SUCCESS', 'FAILED')
BEGIN SELECT RAISE(ABORT, 'Completed stress scenario runs are immutable'); END;

CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_outputs_running
BEFORE INSERT ON stress_scenario_definitions
WHEN (SELECT run_status FROM stress_scenario_run_summary
      WHERE stress_scenario_run_id = NEW.stress_scenario_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stress scenario outputs require a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_shocks_running
BEFORE INSERT ON stress_scenario_factor_shocks
WHEN (SELECT run_status FROM stress_scenario_run_summary
      WHERE stress_scenario_run_id = NEW.stress_scenario_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stress scenario shocks require a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_coverage_running
BEFORE INSERT ON stress_scenario_group_coverage
WHEN (SELECT run_status FROM stress_scenario_run_summary
      WHERE stress_scenario_run_id = NEW.stress_scenario_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stress scenario coverage requires a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_results_running
BEFORE INSERT ON stress_scenario_pnl_results
WHEN (SELECT run_status FROM stress_scenario_run_summary
      WHERE stress_scenario_run_id = NEW.stress_scenario_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stress scenario results require a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_aggregation_running
BEFORE INSERT ON stress_scenario_aggregation_reconciliation
WHEN (SELECT run_status FROM stress_scenario_run_summary
      WHERE stress_scenario_run_id = NEW.stress_scenario_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stress scenario reconciliation requires a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_controls_running
BEFORE INSERT ON stress_scenario_control_results
WHEN (SELECT run_status FROM stress_scenario_run_summary
      WHERE stress_scenario_run_id = NEW.stress_scenario_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stress scenario controls require a running run'); END;

CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_coverage_source
BEFORE INSERT ON stress_scenario_group_coverage
WHEN NOT EXISTS (
    SELECT 1 FROM parametric_risk_group_coverage p
    WHERE p.parametric_run_id = NEW.parametric_run_id
      AND p.aggregation_level = NEW.aggregation_level
      AND p.aggregation_key = NEW.aggregation_key
      AND p.coverage_status = NEW.coverage_status
      AND p.coverage_policy_version = NEW.coverage_policy_version
      AND p.member_contract_count = NEW.member_contract_count
      AND p.active_risk_bearing_count = NEW.active_risk_bearing_count
      AND p.valued_active_count = NEW.valued_active_count
      AND p.unsupported_active_count = NEW.unsupported_active_count
      AND p.blocked_active_count = NEW.blocked_active_count
      AND p.excluded_inactive_count = NEW.excluded_inactive_count
      AND p.out_of_scope_valued_count = NEW.out_of_scope_valued_count
)
BEGIN SELECT RAISE(ABORT, 'Stress scenario coverage differs from Stage 5D'); END;

CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_factor_identity
BEFORE INSERT ON stress_scenario_factor_shocks
WHEN NOT EXISTS (
    SELECT 1 FROM parametric_risk_factors f
    WHERE f.parametric_run_id = NEW.parametric_run_id
      AND f.factor_id = NEW.factor_id
      AND f.factor_ordinal = NEW.factor_ordinal
)
BEGIN SELECT RAISE(ABORT, 'Stress scenario factor ID and ordinal do not match'); END;

CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_success
BEFORE UPDATE OF run_status ON stress_scenario_run_summary
WHEN NEW.run_status = 'SUCCESS' AND (
    NOT EXISTS (
        SELECT 1 FROM parametric_risk_run_summary p
        WHERE p.parametric_run_id = NEW.parametric_run_id
          AND p.run_status = 'SUCCESS' AND p.is_reconciled = 1
          AND p.coverage_status = NEW.coverage_status
          AND p.valuation_run_id = NEW.valuation_run_id
          AND p.exposure_run_id = NEW.exposure_run_id
          AND p.replay_run_id = NEW.replay_run_id
          AND p.historical_risk_run_id = NEW.historical_risk_run_id
          AND p.valuation_date = NEW.valuation_date
    )
    OR (SELECT COUNT(*) FROM stress_scenario_inputs
        WHERE stress_scenario_run_id = NEW.stress_scenario_run_id
          AND presence_status = 'PRESENT') <> 36
    OR (SELECT COUNT(*) FROM stress_scenario_inputs
        WHERE stress_scenario_run_id = NEW.stress_scenario_run_id) <> 36
    OR (SELECT COUNT(*) FROM stress_scenario_definitions
        WHERE stress_scenario_run_id = NEW.stress_scenario_run_id) <> 8
    OR EXISTS (SELECT 1 FROM stress_scenario_definitions
        WHERE stress_scenario_run_id = NEW.stress_scenario_run_id
          AND scenario_id NOT IN (
              'PARALLEL_COMMODITY_UP_20', 'PARALLEL_COMMODITY_DOWN_20',
              'POWER_DOWN_GAS_UP', 'MARKET_BASIS_SPLIT', 'FRONT_END_RALLY',
              'WINTER_SEASONAL_PREMIUM', 'EUR_WEAKENS_CHF_STRENGTHENS_10',
              'COMBINED_ENERGY_DOWN_CHF_STRENGTH'
          ))
    OR (SELECT COUNT(*) FROM stress_scenario_factor_shocks
        WHERE stress_scenario_run_id = NEW.stress_scenario_run_id) <> 776
    OR EXISTS (
        SELECT 1 FROM stress_scenario_definitions d
        WHERE d.stress_scenario_run_id = NEW.stress_scenario_run_id
          AND (SELECT COUNT(*) FROM stress_scenario_factor_shocks f
               WHERE f.stress_scenario_run_id = d.stress_scenario_run_id
                 AND f.scenario_id = d.scenario_id) <> 97
    )
    OR (SELECT COUNT(*) FROM stress_scenario_group_coverage
        WHERE stress_scenario_run_id = NEW.stress_scenario_run_id) <> 18
    OR EXISTS (SELECT 1 FROM stress_scenario_group_coverage
        WHERE stress_scenario_run_id = NEW.stress_scenario_run_id
          AND (blocked_active_count <> 0 OR coverage_status = 'BLOCKED'))
    OR (SELECT COUNT(*) FROM stress_scenario_pnl_results
        WHERE stress_scenario_run_id = NEW.stress_scenario_run_id) <> 288
    OR EXISTS (
        SELECT 1 FROM stress_scenario_definitions d
        WHERE d.stress_scenario_run_id = NEW.stress_scenario_run_id
          AND (SELECT COUNT(*) FROM stress_scenario_pnl_results r
               WHERE r.stress_scenario_run_id = d.stress_scenario_run_id
                 AND r.scenario_id = d.scenario_id) <> 36
    )
    OR (SELECT COUNT(*) FROM stress_scenario_aggregation_reconciliation
        WHERE stress_scenario_run_id = NEW.stress_scenario_run_id) <> 80
    OR EXISTS (
        SELECT 1 FROM stress_scenario_definitions d
        WHERE d.stress_scenario_run_id = NEW.stress_scenario_run_id
          AND (SELECT COUNT(*) FROM stress_scenario_aggregation_reconciliation a
               WHERE a.stress_scenario_run_id = d.stress_scenario_run_id
                 AND a.scenario_id = d.scenario_id) <> 10
    )
    OR (SELECT COUNT(*) FROM stress_scenario_control_results
        WHERE stress_scenario_run_id = NEW.stress_scenario_run_id
          AND severity = 'BLOCKING' AND status = 'PASS') <> 13
    OR EXISTS (SELECT 1 FROM stress_scenario_control_results
        WHERE stress_scenario_run_id = NEW.stress_scenario_run_id
          AND severity = 'BLOCKING' AND status <> 'PASS')
)
BEGIN SELECT RAISE(ABORT, 'Stress scenario success requires complete reconciled outputs'); END;

CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_failed_no_outputs
BEFORE UPDATE OF run_status ON stress_scenario_run_summary
WHEN NEW.run_status = 'FAILED' AND (
    EXISTS (SELECT 1 FROM stress_scenario_definitions WHERE stress_scenario_run_id = NEW.stress_scenario_run_id)
    OR EXISTS (SELECT 1 FROM stress_scenario_factor_shocks WHERE stress_scenario_run_id = NEW.stress_scenario_run_id)
    OR EXISTS (SELECT 1 FROM stress_scenario_group_coverage WHERE stress_scenario_run_id = NEW.stress_scenario_run_id)
    OR EXISTS (SELECT 1 FROM stress_scenario_pnl_results WHERE stress_scenario_run_id = NEW.stress_scenario_run_id)
    OR EXISTS (SELECT 1 FROM stress_scenario_aggregation_reconciliation WHERE stress_scenario_run_id = NEW.stress_scenario_run_id)
)
BEGIN SELECT RAISE(ABORT, 'Failed stress scenario runs cannot retain calculation outputs'); END;

CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_inputs_running
BEFORE INSERT ON stress_scenario_inputs
WHEN (SELECT run_status FROM stress_scenario_run_summary
      WHERE stress_scenario_run_id = NEW.stress_scenario_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stress scenario provenance requires a running run'); END;

CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_inputs_no_update
BEFORE UPDATE ON stress_scenario_inputs
BEGIN SELECT RAISE(ABORT, 'Stress scenario provenance is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_definitions_no_update
BEFORE UPDATE ON stress_scenario_definitions
BEGIN SELECT RAISE(ABORT, 'Stress scenario definitions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_shocks_no_update
BEFORE UPDATE ON stress_scenario_factor_shocks
BEGIN SELECT RAISE(ABORT, 'Stress scenario shocks are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_coverage_no_update
BEFORE UPDATE ON stress_scenario_group_coverage
BEGIN SELECT RAISE(ABORT, 'Stress scenario coverage is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_results_no_update
BEFORE UPDATE ON stress_scenario_pnl_results
BEGIN SELECT RAISE(ABORT, 'Stress scenario results are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_aggregation_no_update
BEFORE UPDATE ON stress_scenario_aggregation_reconciliation
BEGIN SELECT RAISE(ABORT, 'Stress scenario reconciliations are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_controls_no_update
BEFORE UPDATE ON stress_scenario_control_results
BEGIN SELECT RAISE(ABORT, 'Stress scenario controls are immutable'); END;

CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_inputs_no_delete
BEFORE DELETE ON stress_scenario_inputs
WHEN (SELECT run_status FROM stress_scenario_run_summary
      WHERE stress_scenario_run_id = OLD.stress_scenario_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed stress scenario provenance is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_definitions_no_delete
BEFORE DELETE ON stress_scenario_definitions
WHEN (SELECT run_status FROM stress_scenario_run_summary
      WHERE stress_scenario_run_id = OLD.stress_scenario_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed stress scenario definitions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_shocks_no_delete
BEFORE DELETE ON stress_scenario_factor_shocks
WHEN (SELECT run_status FROM stress_scenario_run_summary
      WHERE stress_scenario_run_id = OLD.stress_scenario_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed stress scenario shocks are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_coverage_no_delete
BEFORE DELETE ON stress_scenario_group_coverage
WHEN (SELECT run_status FROM stress_scenario_run_summary
      WHERE stress_scenario_run_id = OLD.stress_scenario_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed stress scenario coverage is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_results_no_delete
BEFORE DELETE ON stress_scenario_pnl_results
WHEN (SELECT run_status FROM stress_scenario_run_summary
      WHERE stress_scenario_run_id = OLD.stress_scenario_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed stress scenario results are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_aggregation_no_delete
BEFORE DELETE ON stress_scenario_aggregation_reconciliation
WHEN (SELECT run_status FROM stress_scenario_run_summary
      WHERE stress_scenario_run_id = OLD.stress_scenario_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed stress scenario reconciliation is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_stress_scenario_controls_no_delete
BEFORE DELETE ON stress_scenario_control_results
WHEN (SELECT run_status FROM stress_scenario_run_summary
      WHERE stress_scenario_run_id = OLD.stress_scenario_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed stress scenario controls are immutable'); END;

CREATE VIEW IF NOT EXISTS stress_scenario_pnl_reporting AS
SELECT r.*, d.description, d.profile, s.parametric_run_id, s.valuation_date,
       s.coverage_status AS run_coverage_status, s.catalog_version,
       s.configuration_hash, s.complete_run_fingerprint
FROM stress_scenario_pnl_results r
JOIN stress_scenario_definitions d
  ON d.stress_scenario_run_id = r.stress_scenario_run_id
 AND d.scenario_id = r.scenario_id
JOIN stress_scenario_run_summary s USING (stress_scenario_run_id)
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS stress_scenario_factor_shock_reporting AS
SELECT f.*, p.factor_type, p.market_id, p.curve_rank, d.description,
       s.parametric_run_id, s.valuation_date
FROM stress_scenario_factor_shocks f
JOIN parametric_risk_factors p
  ON p.parametric_run_id = f.parametric_run_id
 AND p.factor_id = f.factor_id
 AND p.factor_ordinal = f.factor_ordinal
JOIN stress_scenario_definitions d
  ON d.stress_scenario_run_id = f.stress_scenario_run_id
 AND d.scenario_id = f.scenario_id
JOIN stress_scenario_run_summary s USING (stress_scenario_run_id)
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS stress_scenario_coverage_reporting AS
SELECT c.*, s.valuation_date, s.coverage_status AS run_coverage_status,
       s.parametric_run_id
FROM stress_scenario_group_coverage c
JOIN stress_scenario_run_summary s USING (stress_scenario_run_id)
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS stress_scenario_aggregation_reporting AS
SELECT a.*, d.description, s.valuation_date, s.parametric_run_id
FROM stress_scenario_aggregation_reconciliation a
JOIN stress_scenario_definitions d
  ON d.stress_scenario_run_id = a.stress_scenario_run_id
 AND d.scenario_id = a.scenario_id
JOIN stress_scenario_run_summary s USING (stress_scenario_run_id)
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS stress_scenario_run_reconciliation AS
WITH counts AS (
    SELECT s.*,
        (SELECT COUNT(*) FROM stress_scenario_inputs i
         WHERE i.stress_scenario_run_id = s.stress_scenario_run_id) AS input_count,
        (SELECT COUNT(*) FROM stress_scenario_definitions d
         WHERE d.stress_scenario_run_id = s.stress_scenario_run_id) AS definition_count,
        (SELECT COUNT(*) FROM stress_scenario_factor_shocks f
         WHERE f.stress_scenario_run_id = s.stress_scenario_run_id) AS observed_factor_shock_count,
        (SELECT COUNT(*) FROM stress_scenario_group_coverage g
         WHERE g.stress_scenario_run_id = s.stress_scenario_run_id) AS observed_group_count,
        (SELECT COUNT(*) FROM stress_scenario_pnl_results r
         WHERE r.stress_scenario_run_id = s.stress_scenario_run_id) AS observed_result_count,
        (SELECT COUNT(*) FROM stress_scenario_aggregation_reconciliation a
         WHERE a.stress_scenario_run_id = s.stress_scenario_run_id) AS observed_aggregation_count,
        (SELECT COUNT(*) FROM stress_scenario_control_results c
         WHERE c.stress_scenario_run_id = s.stress_scenario_run_id) AS control_count,
        (SELECT COUNT(*) FROM stress_scenario_control_results c
         WHERE c.stress_scenario_run_id = s.stress_scenario_run_id
           AND c.severity = 'BLOCKING' AND c.status = 'FAIL') AS failed_blocking_count
    FROM stress_scenario_run_summary s
)
SELECT counts.*,
    CASE
        WHEN run_status = 'SUCCESS' AND input_count = 36 AND definition_count = 8
            AND observed_factor_shock_count = 776 AND observed_group_count = 18
            AND observed_result_count = 288 AND observed_aggregation_count = 80
            AND control_count = 13 AND failed_blocking_count = 0
            AND blocking_control_count = 0 AND is_reconciled = 1 THEN 1
        WHEN run_status = 'FAILED' AND input_count = 36 AND definition_count = 0
            AND observed_factor_shock_count = 0 AND observed_group_count = 0
            AND observed_result_count = 0 AND observed_aggregation_count = 0
            AND control_count = 13 AND failed_blocking_count = blocking_control_count
            AND blocking_control_count > 0 AND is_reconciled = 0 THEN 1
        ELSE 0
    END AS counts_reconcile
FROM counts;
