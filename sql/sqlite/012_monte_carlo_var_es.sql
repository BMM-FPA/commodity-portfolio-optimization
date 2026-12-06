PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS monte_carlo_risk_run_summary (
    monte_carlo_run_id TEXT PRIMARY KEY CHECK (length(trim(monte_carlo_run_id)) > 0),
    requested_volatility_run_id TEXT NOT NULL CHECK (length(trim(requested_volatility_run_id)) > 0),
    volatility_run_id TEXT REFERENCES volatility_forecast_run_summary(volatility_run_id),
    parametric_run_id TEXT REFERENCES parametric_risk_run_summary(parametric_run_id),
    valuation_run_id TEXT REFERENCES valuation_runs(run_id),
    exposure_run_id TEXT REFERENCES exposure_run_summary(run_id),
    replay_run_id TEXT REFERENCES pnl_run_summary(run_id),
    historical_risk_run_id TEXT REFERENCES historical_risk_run_summary(run_id),
    configuration_version TEXT NOT NULL CHECK (configuration_version = 'stage5f-1.0'),
    configuration_hash TEXT NOT NULL CHECK (length(configuration_hash) = 64),
    configuration_snapshot TEXT NOT NULL,
    simulation_method TEXT NOT NULL CHECK (simulation_method = 'ZERO_MEAN_MULTIVARIATE_NORMAL'),
    simulation_count INTEGER NOT NULL CHECK (simulation_count = 100000),
    seed INTEGER NOT NULL CHECK (seed = 5052026),
    random_number_generator TEXT NOT NULL CHECK (random_number_generator = 'NUMPY_PCG64'),
    normal_transform TEXT NOT NULL CHECK (normal_transform = 'NUMPY_GENERATOR_STANDARD_NORMAL'),
    simulation_tile_size INTEGER NOT NULL CHECK (simulation_tile_size = 256),
    factorization_method TEXT NOT NULL CHECK (factorization_method = 'SYMMETRIC_EIGENVALUE_SQUARE_ROOT'),
    eigenvalue_order TEXT NOT NULL CHECK (eigenvalue_order = 'DESCENDING'),
    factorization_tolerance REAL NOT NULL CHECK (factorization_tolerance = 0.000000000001),
    factorization_tolerance_scaled REAL,
    adjusted_covariance_fingerprint TEXT CHECK (
        adjusted_covariance_fingerprint IS NULL OR length(adjusted_covariance_fingerprint) = 64
    ),
    factor_return_fingerprint TEXT CHECK (
        factor_return_fingerprint IS NULL OR length(factor_return_fingerprint) = 64
    ),
    complete_run_fingerprint TEXT CHECK (
        complete_run_fingerprint IS NULL OR length(complete_run_fingerprint) = 64
    ),
    maximum_eigenvalue_adjustment REAL,
    maximum_covariance_reconstruction_error REAL,
    python_version TEXT,
    numpy_version TEXT,
    runtime_metadata_json TEXT,
    runtime_fingerprint TEXT CHECK (runtime_fingerprint IS NULL OR length(runtime_fingerprint) = 64),
    valuation_date TEXT NOT NULL,
    forecast_horizon INTEGER NOT NULL CHECK (forecast_horizon = 1),
    forecast_horizon_unit TEXT NOT NULL CHECK (forecast_horizon_unit = 'BUSINESS_DAY'),
    rerun_version INTEGER NOT NULL CHECK (rerun_version >= 0),
    rerun_reason TEXT,
    run_status TEXT NOT NULL CHECK (run_status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    coverage_status TEXT CHECK (coverage_status IN ('FULL', 'PARTIAL', 'FAILED')),
    started_at TEXT NOT NULL,
    completed_at TEXT,
    blocking_control_count INTEGER NOT NULL DEFAULT 0 CHECK (blocking_control_count >= 0),
    warning_control_count INTEGER NOT NULL DEFAULT 0 CHECK (warning_control_count IN (0, 1)),
    is_reconciled INTEGER NOT NULL DEFAULT 0 CHECK (is_reconciled IN (0, 1)),
    CHECK (monte_carlo_run_id <> requested_volatility_run_id),
    CHECK (monte_carlo_run_id <> volatility_run_id),
    CHECK (monte_carlo_run_id <> parametric_run_id),
    CHECK (monte_carlo_run_id <> valuation_run_id),
    CHECK (monte_carlo_run_id <> exposure_run_id),
    CHECK (monte_carlo_run_id <> replay_run_id),
    CHECK (monte_carlo_run_id <> historical_risk_run_id),
    CHECK (volatility_run_id IS NULL OR volatility_run_id = requested_volatility_run_id),
    CHECK (rerun_version = 0 OR (rerun_reason IS NOT NULL AND length(trim(rerun_reason)) > 0)),
    CHECK (
        (run_status = 'RUNNING' AND coverage_status IS NULL AND completed_at IS NULL
            AND is_reconciled = 0)
        OR (run_status = 'FAILED' AND coverage_status = 'FAILED' AND completed_at IS NOT NULL
            AND blocking_control_count > 0 AND is_reconciled = 0)
        OR (run_status = 'SUCCESS' AND coverage_status IN ('FULL', 'PARTIAL')
            AND completed_at IS NOT NULL AND blocking_control_count = 0 AND is_reconciled = 1
            AND volatility_run_id IS NOT NULL AND parametric_run_id IS NOT NULL
            AND valuation_run_id IS NOT NULL AND exposure_run_id IS NOT NULL
            AND replay_run_id IS NOT NULL AND historical_risk_run_id IS NOT NULL
            AND adjusted_covariance_fingerprint IS NOT NULL
            AND factor_return_fingerprint IS NOT NULL AND complete_run_fingerprint IS NOT NULL
            AND maximum_eigenvalue_adjustment IS NOT NULL
            AND maximum_covariance_reconstruction_error IS NOT NULL
            AND factorization_tolerance_scaled IS NOT NULL
            AND factorization_tolerance_scaled > 0
            AND python_version IS NOT NULL AND numpy_version IS NOT NULL
            AND runtime_metadata_json IS NOT NULL AND runtime_fingerprint IS NOT NULL)
    ),
    UNIQUE (monte_carlo_run_id, parametric_run_id),
    FOREIGN KEY (volatility_run_id, parametric_run_id)
        REFERENCES volatility_forecast_run_summary(volatility_run_id, parametric_run_id),
    FOREIGN KEY (parametric_run_id, replay_run_id)
        REFERENCES parametric_risk_run_summary(parametric_run_id, replay_run_id),
    FOREIGN KEY (parametric_run_id, historical_risk_run_id)
        REFERENCES parametric_risk_run_summary(parametric_run_id, historical_risk_run_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_monte_carlo_execution
ON monte_carlo_risk_run_summary (requested_volatility_run_id, configuration_hash, rerun_version)
WHERE run_status IN ('RUNNING', 'SUCCESS');

CREATE TABLE IF NOT EXISTS monte_carlo_risk_inputs (
    monte_carlo_run_id TEXT NOT NULL REFERENCES monte_carlo_risk_run_summary(monte_carlo_run_id),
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
        'parametric_risk_control_results', 'volatility_forecast_run_summary',
        'volatility_forecast_inputs', 'volatility_forecast_weights', 'volatility_forecast_factors',
        'volatility_forecast_covariance', 'volatility_forecast_group_coverage',
        'volatility_forecast_group_volatility', 'volatility_forecast_control_results'
    )),
    source_run_id TEXT,
    selection_scope TEXT NOT NULL,
    source_version TEXT,
    record_count INTEGER,
    content_fingerprint TEXT,
    presence_status TEXT NOT NULL CHECK (presence_status IN ('PRESENT', 'MISSING', 'NOT_EVALUATED')),
    status_reason TEXT,
    PRIMARY KEY (monte_carlo_run_id, dataset_name),
    CHECK (
        (presence_status = 'PRESENT' AND record_count IS NOT NULL AND record_count >= 0
            AND content_fingerprint IS NOT NULL AND length(content_fingerprint) = 64
            AND status_reason IS NULL)
        OR (presence_status IN ('MISSING', 'NOT_EVALUATED')
            AND record_count IS NULL AND content_fingerprint IS NULL AND status_reason IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS monte_carlo_factor_loadings (
    monte_carlo_run_id TEXT NOT NULL REFERENCES monte_carlo_risk_run_summary(monte_carlo_run_id),
    factor_ordinal_1 INTEGER NOT NULL CHECK (factor_ordinal_1 BETWEEN 1 AND 97),
    factor_ordinal_2 INTEGER NOT NULL CHECK (factor_ordinal_2 BETWEEN 1 AND 97),
    loading REAL NOT NULL CHECK (loading = loading AND abs(loading) < 1.7976931348623157e308),
    PRIMARY KEY (monte_carlo_run_id, factor_ordinal_1, factor_ordinal_2)
);

CREATE TABLE IF NOT EXISTS monte_carlo_factorization_eigenvalues (
    monte_carlo_run_id TEXT NOT NULL REFERENCES monte_carlo_risk_run_summary(monte_carlo_run_id),
    eigen_ordinal INTEGER NOT NULL CHECK (eigen_ordinal BETWEEN 1 AND 97),
    raw_eigenvalue REAL NOT NULL CHECK (raw_eigenvalue = raw_eigenvalue
        AND abs(raw_eigenvalue) < 1.7976931348623157e308),
    effective_eigenvalue REAL NOT NULL CHECK (effective_eigenvalue >= 0
        AND effective_eigenvalue = effective_eigenvalue
        AND effective_eigenvalue < 1.7976931348623157e308),
    cluster_id INTEGER NOT NULL CHECK (cluster_id BETWEEN 1 AND 97),
    canonical_pivot_ordinal INTEGER NOT NULL CHECK (canonical_pivot_ordinal BETWEEN 1 AND 97),
    PRIMARY KEY (monte_carlo_run_id, eigen_ordinal)
);

CREATE TABLE IF NOT EXISTS monte_carlo_risk_group_coverage (
    monte_carlo_run_id TEXT NOT NULL REFERENCES monte_carlo_risk_run_summary(monte_carlo_run_id),
    parametric_run_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL CHECK (coverage_status IN (
        'FULLY_MEASURED', 'PARTIALLY_MEASURED', 'UNSUPPORTED_ACTIVE',
        'EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE'
    )),
    coverage_policy_version TEXT NOT NULL,
    member_contract_count INTEGER NOT NULL CHECK (member_contract_count >= 0),
    active_risk_bearing_count INTEGER NOT NULL CHECK (active_risk_bearing_count >= 0),
    valued_active_count INTEGER NOT NULL CHECK (valued_active_count >= 0),
    unsupported_active_count INTEGER NOT NULL CHECK (unsupported_active_count >= 0),
    blocked_active_count INTEGER NOT NULL CHECK (blocked_active_count = 0),
    excluded_inactive_count INTEGER NOT NULL CHECK (excluded_inactive_count >= 0),
    out_of_scope_valued_count INTEGER NOT NULL CHECK (out_of_scope_valued_count >= 0),
    PRIMARY KEY (monte_carlo_run_id, aggregation_level, aggregation_key),
    UNIQUE (monte_carlo_run_id, aggregation_level, aggregation_key, coverage_status),
    FOREIGN KEY (monte_carlo_run_id, parametric_run_id)
        REFERENCES monte_carlo_risk_run_summary(monte_carlo_run_id, parametric_run_id),
    FOREIGN KEY (parametric_run_id, aggregation_level, aggregation_key, coverage_status)
        REFERENCES parametric_risk_group_coverage(
            parametric_run_id, aggregation_level, aggregation_key, coverage_status
        )
);

CREATE TABLE IF NOT EXISTS monte_carlo_var_es (
    monte_carlo_run_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (currency IN ('EUR', 'CHF')),
    confidence_level REAL NOT NULL CHECK (confidence_level IN (0.95, 0.99)),
    scenario_count INTEGER,
    pnl_mean REAL,
    pnl_standard_deviation REAL,
    var_rank_index INTEGER,
    es_tail_count INTEGER,
    value_at_risk_loss REAL,
    expected_shortfall_loss REAL,
    var_boundary_pnl REAL,
    es_tail_mean_pnl REAL,
    batch_var_mean REAL,
    batch_var_standard_error REAL,
    batch_es_mean REAL,
    batch_es_standard_error REAL,
    var_stability_difference REAL,
    es_stability_difference REAL,
    var_stability_threshold REAL,
    es_stability_threshold REAL,
    stability_status TEXT CHECK (stability_status IN ('PASS', 'WARN')),
    pnl_stream_fingerprint TEXT,
    PRIMARY KEY (monte_carlo_run_id, aggregation_level, aggregation_key, currency, confidence_level),
    FOREIGN KEY (monte_carlo_run_id, aggregation_level, aggregation_key, coverage_status)
        REFERENCES monte_carlo_risk_group_coverage(
            monte_carlo_run_id, aggregation_level, aggregation_key, coverage_status
        ),
    CHECK (
        (coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED')
            AND scenario_count = 100000 AND pnl_mean IS NOT NULL
            AND pnl_standard_deviation IS NOT NULL AND pnl_standard_deviation >= 0
            AND var_rank_index = CASE confidence_level WHEN 0.95 THEN 95000 ELSE 99000 END
            AND es_tail_count = CASE confidence_level WHEN 0.95 THEN 5000 ELSE 1000 END
            AND value_at_risk_loss IS NOT NULL AND value_at_risk_loss >= 0
            AND expected_shortfall_loss IS NOT NULL
            AND expected_shortfall_loss >= value_at_risk_loss
            AND var_boundary_pnl = -value_at_risk_loss
            AND es_tail_mean_pnl = -expected_shortfall_loss
            AND batch_var_mean IS NOT NULL AND batch_var_standard_error IS NOT NULL
            AND batch_es_mean IS NOT NULL AND batch_es_standard_error IS NOT NULL
            AND var_stability_difference IS NOT NULL AND es_stability_difference IS NOT NULL
            AND var_stability_threshold IS NOT NULL AND var_stability_threshold > 0
            AND es_stability_threshold IS NOT NULL AND es_stability_threshold > 0
            AND stability_status IS NOT NULL AND pnl_stream_fingerprint IS NOT NULL
            AND length(pnl_stream_fingerprint) = 64)
        OR (coverage_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND scenario_count = 100000 AND pnl_mean = 0 AND pnl_standard_deviation = 0
            AND var_rank_index = CASE confidence_level WHEN 0.95 THEN 95000 ELSE 99000 END
            AND es_tail_count = CASE confidence_level WHEN 0.95 THEN 5000 ELSE 1000 END
            AND value_at_risk_loss = 0 AND expected_shortfall_loss = 0
            AND var_boundary_pnl = 0 AND es_tail_mean_pnl = 0
            AND batch_var_mean = 0 AND batch_var_standard_error = 0
            AND batch_es_mean = 0 AND batch_es_standard_error = 0
            AND var_stability_difference = 0 AND es_stability_difference = 0
            AND var_stability_threshold > 0 AND es_stability_threshold > 0
            AND stability_status = 'PASS' AND pnl_stream_fingerprint IS NOT NULL
            AND length(pnl_stream_fingerprint) = 64)
        OR (coverage_status = 'UNSUPPORTED_ACTIVE'
            AND scenario_count IS NULL AND pnl_mean IS NULL AND pnl_standard_deviation IS NULL
            AND var_rank_index IS NULL AND es_tail_count IS NULL
            AND value_at_risk_loss IS NULL AND expected_shortfall_loss IS NULL
            AND var_boundary_pnl IS NULL AND es_tail_mean_pnl IS NULL
            AND batch_var_mean IS NULL AND batch_var_standard_error IS NULL
            AND batch_es_mean IS NULL AND batch_es_standard_error IS NULL
            AND var_stability_difference IS NULL AND es_stability_difference IS NULL
            AND var_stability_threshold IS NULL AND es_stability_threshold IS NULL
            AND stability_status IS NULL AND pnl_stream_fingerprint IS NULL)
    ),
    UNIQUE (
        monte_carlo_run_id, aggregation_level, aggregation_key, currency,
        confidence_level, coverage_status
    )
);

CREATE TABLE IF NOT EXISTS monte_carlo_risk_batch_diagnostics (
    monte_carlo_run_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (currency IN ('EUR', 'CHF')),
    confidence_level REAL NOT NULL CHECK (confidence_level IN (0.95, 0.99)),
    batch_index INTEGER NOT NULL CHECK (batch_index BETWEEN 1 AND 10),
    scenario_count INTEGER,
    pnl_mean REAL,
    pnl_standard_deviation REAL,
    var_rank_index INTEGER,
    es_tail_count INTEGER,
    value_at_risk_loss REAL,
    expected_shortfall_loss REAL,
    pnl_stream_fingerprint TEXT,
    PRIMARY KEY (
        monte_carlo_run_id, aggregation_level, aggregation_key, currency, confidence_level, batch_index
    ),
    FOREIGN KEY (
        monte_carlo_run_id, aggregation_level, aggregation_key, currency,
        confidence_level, coverage_status
    )
        REFERENCES monte_carlo_var_es(
            monte_carlo_run_id, aggregation_level, aggregation_key, currency,
            confidence_level, coverage_status
        ),
    CHECK (
        (coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED')
            AND scenario_count = 10000 AND pnl_mean IS NOT NULL
            AND pnl_standard_deviation IS NOT NULL AND pnl_standard_deviation >= 0
            AND var_rank_index = CASE confidence_level WHEN 0.95 THEN 9500 ELSE 9900 END
            AND es_tail_count = CASE confidence_level WHEN 0.95 THEN 500 ELSE 100 END
            AND value_at_risk_loss IS NOT NULL AND value_at_risk_loss >= 0
            AND expected_shortfall_loss IS NOT NULL
            AND expected_shortfall_loss >= value_at_risk_loss
            AND pnl_stream_fingerprint IS NOT NULL AND length(pnl_stream_fingerprint) = 64)
        OR (coverage_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND scenario_count = 10000 AND pnl_mean = 0 AND pnl_standard_deviation = 0
            AND var_rank_index = CASE confidence_level WHEN 0.95 THEN 9500 ELSE 9900 END
            AND es_tail_count = CASE confidence_level WHEN 0.95 THEN 500 ELSE 100 END
            AND value_at_risk_loss = 0 AND expected_shortfall_loss = 0
            AND pnl_stream_fingerprint IS NOT NULL AND length(pnl_stream_fingerprint) = 64)
        OR (coverage_status = 'UNSUPPORTED_ACTIVE'
            AND scenario_count IS NULL AND pnl_mean IS NULL AND pnl_standard_deviation IS NULL
            AND var_rank_index IS NULL AND es_tail_count IS NULL
            AND value_at_risk_loss IS NULL AND expected_shortfall_loss IS NULL
            AND pnl_stream_fingerprint IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS monte_carlo_aggregation_reconciliation (
    monte_carlo_run_id TEXT NOT NULL REFERENCES monte_carlo_risk_run_summary(monte_carlo_run_id),
    aggregation_level TEXT NOT NULL CHECK (aggregation_level IN (
        'BOOK', 'COMMODITY', 'MARKET', 'DIRECTION', 'CONTRACT_STATUS'
    )),
    currency TEXT NOT NULL CHECK (currency IN ('EUR', 'CHF')),
    reconciliation_status TEXT NOT NULL CHECK (reconciliation_status IN ('PASS', 'NOT_APPLICABLE')),
    scenario_count INTEGER,
    reconciled_scenario_count INTEGER,
    worst_scenario_index INTEGER,
    maximum_absolute_residual REAL,
    tolerance_at_worst_scenario REAL,
    PRIMARY KEY (monte_carlo_run_id, aggregation_level, currency)
    ,CHECK (
        (reconciliation_status = 'PASS' AND scenario_count = 100000
            AND reconciled_scenario_count = 100000
            AND worst_scenario_index BETWEEN 1 AND 100000
            AND maximum_absolute_residual >= 0 AND tolerance_at_worst_scenario > 0)
        OR (reconciliation_status = 'NOT_APPLICABLE' AND scenario_count = 0
            AND reconciled_scenario_count = 0 AND worst_scenario_index IS NULL
            AND maximum_absolute_residual IS NULL AND tolerance_at_worst_scenario IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS monte_carlo_risk_control_results (
    monte_carlo_run_id TEXT NOT NULL REFERENCES monte_carlo_risk_run_summary(monte_carlo_run_id),
    control_name TEXT NOT NULL CHECK (control_name IN (
        'source_run_eligibility', 'source_coverage_reconciliation', 'input_provenance_integrity',
        'factor_identity_reconciliation', 'covariance_input_reconciliation',
        'covariance_factorization_integrity', 'rng_policy_integrity', 'simulation_integrity',
        'scenario_pnl_integrity', 'group_coverage_reconciliation',
        'group_sensitivity_reconciliation', 'portfolio_aggregation_reconciliation',
        'var_es_reconciliation', 'output_reconciliation', 'simulation_stability'
    )),
    severity TEXT NOT NULL CHECK (severity IN ('BLOCKING', 'WARNING')),
    status TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL', 'WARN', 'NOT_EVALUATED')),
    expected_value TEXT NOT NULL,
    observed_value TEXT NOT NULL,
    exception_message TEXT,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (monte_carlo_run_id, control_name),
    CHECK (
        (severity = 'BLOCKING' AND status IN ('PASS', 'FAIL')
            AND ((status = 'PASS' AND exception_message IS NULL)
                OR (status = 'FAIL' AND exception_message IS NOT NULL)))
        OR (severity = 'WARNING' AND status IN ('PASS', 'WARN', 'NOT_EVALUATED')
            AND ((status = 'PASS' AND exception_message IS NULL)
                OR (status IN ('WARN', 'NOT_EVALUATED') AND exception_message IS NOT NULL)))
    )
);

CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_starts_running
BEFORE INSERT ON monte_carlo_risk_run_summary
WHEN NEW.run_status <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Monte Carlo runs must start in RUNNING state'); END;

CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_terminal
BEFORE UPDATE ON monte_carlo_risk_run_summary
WHEN OLD.run_status IN ('SUCCESS', 'FAILED')
BEGIN SELECT RAISE(ABORT, 'Completed Monte Carlo runs are immutable'); END;

CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_success
BEFORE UPDATE OF run_status ON monte_carlo_risk_run_summary
WHEN NEW.run_status = 'SUCCESS' AND (
    NOT EXISTS (
        SELECT 1 FROM volatility_forecast_run_summary v
        WHERE v.volatility_run_id = NEW.volatility_run_id
          AND v.parametric_run_id = NEW.parametric_run_id
          AND v.run_status = 'SUCCESS' AND v.is_reconciled = 1
          AND v.coverage_status = NEW.coverage_status
          AND v.forecast_as_of_date = NEW.valuation_date
          AND v.forecast_horizon = NEW.forecast_horizon
          AND v.forecast_horizon_unit = NEW.forecast_horizon_unit
          AND v.valuation_run_id = NEW.valuation_run_id
          AND v.exposure_run_id = NEW.exposure_run_id
          AND v.replay_run_id = NEW.replay_run_id
          AND v.historical_risk_run_id = NEW.historical_risk_run_id
    )
    OR (SELECT COUNT(*) FROM monte_carlo_risk_inputs
        WHERE monte_carlo_run_id = NEW.monte_carlo_run_id
          AND presence_status = 'PRESENT') <> 44
    OR (SELECT COUNT(*) FROM monte_carlo_risk_inputs
        WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 44
    OR (SELECT COUNT(*) FROM monte_carlo_factor_loadings
        WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 9409
    OR (SELECT COUNT(*) FROM monte_carlo_factorization_eigenvalues
        WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 97
    OR (SELECT COUNT(*) FROM monte_carlo_risk_group_coverage
        WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 18
    OR EXISTS (SELECT 1 FROM monte_carlo_risk_group_coverage
        WHERE monte_carlo_run_id = NEW.monte_carlo_run_id AND blocked_active_count <> 0)
    OR (SELECT COUNT(*) FROM monte_carlo_var_es
        WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 72
    OR (SELECT COUNT(*) FROM monte_carlo_risk_batch_diagnostics
        WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 720
    OR (SELECT COUNT(*) FROM monte_carlo_aggregation_reconciliation
        WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 10
    OR (SELECT COUNT(*) FROM monte_carlo_risk_control_results
        WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 15
    OR (SELECT COUNT(*) FROM monte_carlo_risk_control_results
        WHERE monte_carlo_run_id = NEW.monte_carlo_run_id
          AND severity = 'BLOCKING' AND status = 'PASS') <> 14
    OR EXISTS (SELECT 1 FROM monte_carlo_risk_control_results
        WHERE monte_carlo_run_id = NEW.monte_carlo_run_id
          AND severity = 'BLOCKING' AND status <> 'PASS')
    OR (SELECT COUNT(*) FROM monte_carlo_risk_control_results
        WHERE monte_carlo_run_id = NEW.monte_carlo_run_id
          AND severity = 'WARNING' AND status IN ('PASS', 'WARN')) <> 1
    OR EXISTS (SELECT 1 FROM monte_carlo_risk_control_results
        WHERE monte_carlo_run_id = NEW.monte_carlo_run_id
          AND severity = 'WARNING' AND status = 'NOT_EVALUATED')
    OR NEW.warning_control_count <> (
        SELECT COUNT(*) FROM monte_carlo_risk_control_results
        WHERE monte_carlo_run_id = NEW.monte_carlo_run_id
          AND severity = 'WARNING' AND status = 'WARN'
    )
)
BEGIN SELECT RAISE(ABORT, 'Monte Carlo success requires complete reconciled outputs'); END;

CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_failed_no_outputs
BEFORE UPDATE OF run_status ON monte_carlo_risk_run_summary
WHEN NEW.run_status = 'FAILED' AND (
    EXISTS (SELECT 1 FROM monte_carlo_factor_loadings WHERE monte_carlo_run_id = NEW.monte_carlo_run_id)
    OR EXISTS (SELECT 1 FROM monte_carlo_factorization_eigenvalues WHERE monte_carlo_run_id = NEW.monte_carlo_run_id)
    OR EXISTS (SELECT 1 FROM monte_carlo_risk_group_coverage WHERE monte_carlo_run_id = NEW.monte_carlo_run_id)
    OR EXISTS (SELECT 1 FROM monte_carlo_var_es WHERE monte_carlo_run_id = NEW.monte_carlo_run_id)
    OR EXISTS (SELECT 1 FROM monte_carlo_risk_batch_diagnostics WHERE monte_carlo_run_id = NEW.monte_carlo_run_id)
    OR EXISTS (SELECT 1 FROM monte_carlo_aggregation_reconciliation WHERE monte_carlo_run_id = NEW.monte_carlo_run_id)
)
BEGIN SELECT RAISE(ABORT, 'Failed Monte Carlo runs cannot retain calculation outputs'); END;

CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_inputs_running
BEFORE INSERT ON monte_carlo_risk_inputs
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Monte Carlo provenance requires a running run'); END;

CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_loadings_running
BEFORE INSERT ON monte_carlo_factor_loadings
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Monte Carlo outputs require a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_eigenvalues_running
BEFORE INSERT ON monte_carlo_factorization_eigenvalues
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Monte Carlo outputs require a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_coverage_running
BEFORE INSERT ON monte_carlo_risk_group_coverage
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Monte Carlo outputs require a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_results_running
BEFORE INSERT ON monte_carlo_var_es
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Monte Carlo outputs require a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_batches_running
BEFORE INSERT ON monte_carlo_risk_batch_diagnostics
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Monte Carlo outputs require a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_aggregation_running
BEFORE INSERT ON monte_carlo_aggregation_reconciliation
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Monte Carlo outputs require a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_controls_running
BEFORE INSERT ON monte_carlo_risk_control_results
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = NEW.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Monte Carlo controls require a running run'); END;

CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_coverage_source
BEFORE INSERT ON monte_carlo_risk_group_coverage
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
BEGIN SELECT RAISE(ABORT, 'Monte Carlo coverage differs from Stage 5D'); END;

CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_input_no_update
BEFORE UPDATE ON monte_carlo_risk_inputs
BEGIN SELECT RAISE(ABORT, 'Monte Carlo provenance is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_loadings_no_update
BEFORE UPDATE ON monte_carlo_factor_loadings
BEGIN SELECT RAISE(ABORT, 'Monte Carlo factor loadings are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_eigenvalues_no_update
BEFORE UPDATE ON monte_carlo_factorization_eigenvalues
BEGIN SELECT RAISE(ABORT, 'Monte Carlo eigenvalues are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_coverage_no_update
BEFORE UPDATE ON monte_carlo_risk_group_coverage
BEGIN SELECT RAISE(ABORT, 'Monte Carlo coverage is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_results_no_update
BEFORE UPDATE ON monte_carlo_var_es
BEGIN SELECT RAISE(ABORT, 'Monte Carlo risk results are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_batches_no_update
BEFORE UPDATE ON monte_carlo_risk_batch_diagnostics
BEGIN SELECT RAISE(ABORT, 'Monte Carlo batch diagnostics are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_aggregation_no_update
BEFORE UPDATE ON monte_carlo_aggregation_reconciliation
BEGIN SELECT RAISE(ABORT, 'Monte Carlo aggregation diagnostics are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_controls_no_update
BEFORE UPDATE ON monte_carlo_risk_control_results
BEGIN SELECT RAISE(ABORT, 'Monte Carlo controls are immutable'); END;

CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_input_no_delete
BEFORE DELETE ON monte_carlo_risk_inputs
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = OLD.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed Monte Carlo provenance is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_loadings_no_delete
BEFORE DELETE ON monte_carlo_factor_loadings
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = OLD.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed Monte Carlo loadings are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_eigenvalues_no_delete
BEFORE DELETE ON monte_carlo_factorization_eigenvalues
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = OLD.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed Monte Carlo eigenvalues are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_coverage_no_delete
BEFORE DELETE ON monte_carlo_risk_group_coverage
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = OLD.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed Monte Carlo coverage is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_results_no_delete
BEFORE DELETE ON monte_carlo_var_es
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = OLD.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed Monte Carlo results are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_batches_no_delete
BEFORE DELETE ON monte_carlo_risk_batch_diagnostics
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = OLD.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed Monte Carlo batch diagnostics are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_aggregation_no_delete
BEFORE DELETE ON monte_carlo_aggregation_reconciliation
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = OLD.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed Monte Carlo aggregation diagnostics are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_monte_carlo_controls_no_delete
BEFORE DELETE ON monte_carlo_risk_control_results
WHEN (SELECT run_status FROM monte_carlo_risk_run_summary
      WHERE monte_carlo_run_id = OLD.monte_carlo_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed Monte Carlo controls are immutable'); END;

CREATE VIEW IF NOT EXISTS monte_carlo_var_es_reporting AS
SELECT r.*, s.volatility_run_id, s.parametric_run_id, s.valuation_date,
       s.forecast_horizon, s.forecast_horizon_unit, s.simulation_count, s.seed,
       s.random_number_generator, s.numpy_version, s.runtime_fingerprint,
       s.complete_run_fingerprint
FROM monte_carlo_var_es r
JOIN monte_carlo_risk_run_summary s USING (monte_carlo_run_id)
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS monte_carlo_group_reporting AS
SELECT c.*, s.volatility_run_id, s.parametric_run_id, s.valuation_date,
       s.coverage_status AS run_coverage_status
FROM monte_carlo_risk_group_coverage c
JOIN monte_carlo_risk_run_summary s USING (monte_carlo_run_id)
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS monte_carlo_diagnostics_reporting AS
SELECT b.*, s.volatility_run_id, s.seed, s.random_number_generator,
       s.numpy_version, s.runtime_fingerprint
FROM monte_carlo_risk_batch_diagnostics b
JOIN monte_carlo_risk_run_summary s USING (monte_carlo_run_id)
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS monte_carlo_factor_loading_reporting AS
SELECT l.*, f1.factor_id AS factor_id_1, f2.factor_id AS factor_id_2,
       s.volatility_run_id, s.adjusted_covariance_fingerprint
FROM monte_carlo_factor_loadings l
JOIN monte_carlo_risk_run_summary s USING (monte_carlo_run_id)
JOIN volatility_forecast_factors f1
  ON f1.volatility_run_id = s.volatility_run_id AND f1.factor_ordinal = l.factor_ordinal_1
JOIN volatility_forecast_factors f2
  ON f2.volatility_run_id = s.volatility_run_id AND f2.factor_ordinal = l.factor_ordinal_2
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS monte_carlo_risk_run_reconciliation AS
WITH counts AS (
    SELECT s.*,
        (SELECT COUNT(*) FROM monte_carlo_risk_inputs i
         WHERE i.monte_carlo_run_id = s.monte_carlo_run_id) AS input_count,
        (SELECT COUNT(*) FROM monte_carlo_factor_loadings l
         WHERE l.monte_carlo_run_id = s.monte_carlo_run_id) AS loading_count,
        (SELECT COUNT(*) FROM monte_carlo_factorization_eigenvalues e
         WHERE e.monte_carlo_run_id = s.monte_carlo_run_id) AS eigenvalue_count,
        (SELECT COUNT(*) FROM monte_carlo_risk_group_coverage g
         WHERE g.monte_carlo_run_id = s.monte_carlo_run_id) AS group_count,
        (SELECT COUNT(*) FROM monte_carlo_var_es r
         WHERE r.monte_carlo_run_id = s.monte_carlo_run_id) AS result_count,
        (SELECT COUNT(*) FROM monte_carlo_risk_batch_diagnostics b
         WHERE b.monte_carlo_run_id = s.monte_carlo_run_id) AS batch_count,
        (SELECT COUNT(*) FROM monte_carlo_aggregation_reconciliation a
         WHERE a.monte_carlo_run_id = s.monte_carlo_run_id) AS aggregation_count,
        (SELECT COUNT(*) FROM monte_carlo_risk_control_results c
         WHERE c.monte_carlo_run_id = s.monte_carlo_run_id) AS control_count,
        (SELECT COUNT(*) FROM monte_carlo_risk_control_results c
         WHERE c.monte_carlo_run_id = s.monte_carlo_run_id
           AND c.severity = 'BLOCKING' AND c.status = 'FAIL') AS failed_blocking_count,
        (SELECT COUNT(*) FROM monte_carlo_risk_control_results c
         WHERE c.monte_carlo_run_id = s.monte_carlo_run_id
           AND c.severity = 'WARNING' AND c.status = 'WARN') AS warning_count
    FROM monte_carlo_risk_run_summary s
)
SELECT counts.*,
    CASE
        WHEN run_status = 'SUCCESS' AND input_count = 44 AND loading_count = 9409
            AND eigenvalue_count = 97 AND group_count = 18 AND result_count = 72
            AND batch_count = 720 AND aggregation_count = 10 AND control_count = 15
            AND failed_blocking_count = 0 AND warning_count = warning_control_count
            AND is_reconciled = 1 THEN 1
        WHEN run_status = 'FAILED' AND input_count = 44 AND loading_count = 0
            AND eigenvalue_count = 0 AND group_count = 0 AND result_count = 0
            AND batch_count = 0 AND aggregation_count = 0 AND control_count = 15
            AND failed_blocking_count = blocking_control_count AND blocking_control_count > 0
            AND is_reconciled = 0 THEN 1
        ELSE 0
    END AS counts_reconcile
FROM counts;
