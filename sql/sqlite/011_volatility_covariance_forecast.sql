PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS volatility_forecast_run_summary (
    volatility_run_id TEXT PRIMARY KEY CHECK (length(trim(volatility_run_id)) > 0),
    requested_parametric_run_id TEXT NOT NULL CHECK (length(trim(requested_parametric_run_id)) > 0),
    parametric_run_id TEXT REFERENCES parametric_risk_run_summary(parametric_run_id),
    valuation_run_id TEXT REFERENCES valuation_runs(run_id),
    exposure_run_id TEXT REFERENCES exposure_run_summary(run_id),
    replay_run_id TEXT REFERENCES pnl_run_summary(run_id),
    historical_risk_run_id TEXT REFERENCES historical_risk_run_summary(run_id),
    configuration_version TEXT NOT NULL CHECK (configuration_version = 'stage5e-1.0'),
    configuration_hash TEXT NOT NULL CHECK (length(configuration_hash) = 64),
    configuration_snapshot TEXT NOT NULL,
    decay_lambda REAL NOT NULL CHECK (decay_lambda = 0.94),
    forecast_method TEXT NOT NULL CHECK (forecast_method = 'ZERO_MEAN_NORMALIZED_EWMA'),
    forecast_as_of_date TEXT NOT NULL,
    forecast_horizon INTEGER NOT NULL CHECK (forecast_horizon = 1),
    forecast_horizon_unit TEXT NOT NULL CHECK (forecast_horizon_unit = 'BUSINESS_DAY'),
    rerun_version INTEGER NOT NULL CHECK (rerun_version >= 0),
    rerun_reason TEXT,
    run_status TEXT NOT NULL CHECK (run_status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    coverage_status TEXT CHECK (coverage_status IN ('FULL', 'PARTIAL', 'FAILED')),
    started_at TEXT NOT NULL,
    completed_at TEXT,
    blocking_control_count INTEGER NOT NULL DEFAULT 0 CHECK (blocking_control_count >= 0),
    is_reconciled INTEGER NOT NULL DEFAULT 0 CHECK (is_reconciled IN (0, 1)),
    minimum_eigenvalue REAL,
    eigenvalue_tolerance REAL,
    CHECK (volatility_run_id <> requested_parametric_run_id),
    CHECK (valuation_run_id IS NULL OR volatility_run_id <> valuation_run_id),
    CHECK (exposure_run_id IS NULL OR volatility_run_id <> exposure_run_id),
    CHECK (replay_run_id IS NULL OR volatility_run_id <> replay_run_id),
    CHECK (historical_risk_run_id IS NULL OR volatility_run_id <> historical_risk_run_id),
    CHECK (parametric_run_id IS NULL OR parametric_run_id = requested_parametric_run_id),
    CHECK (rerun_version = 0 OR (rerun_reason IS NOT NULL AND length(trim(rerun_reason)) > 0)),
    CHECK (
        (run_status = 'RUNNING' AND coverage_status IS NULL AND completed_at IS NULL
            AND is_reconciled = 0)
        OR (run_status = 'FAILED' AND coverage_status IS NOT NULL AND coverage_status = 'FAILED' AND completed_at IS NOT NULL
            AND blocking_control_count > 0 AND is_reconciled = 0)
        OR (run_status = 'SUCCESS' AND coverage_status IS NOT NULL AND coverage_status IN ('FULL', 'PARTIAL')
            AND completed_at IS NOT NULL AND blocking_control_count = 0 AND is_reconciled = 1
            AND parametric_run_id IS NOT NULL AND valuation_run_id IS NOT NULL
            AND exposure_run_id IS NOT NULL AND replay_run_id IS NOT NULL
            AND historical_risk_run_id IS NOT NULL AND minimum_eigenvalue IS NOT NULL
            AND eigenvalue_tolerance IS NOT NULL AND minimum_eigenvalue >= -eigenvalue_tolerance)
    ),
    UNIQUE (volatility_run_id, parametric_run_id),
    UNIQUE (volatility_run_id, replay_run_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_volatility_forecast_execution
ON volatility_forecast_run_summary (requested_parametric_run_id, configuration_hash, rerun_version)
WHERE run_status IN ('RUNNING', 'SUCCESS');

CREATE TABLE IF NOT EXISTS volatility_forecast_inputs (
    volatility_run_id TEXT NOT NULL REFERENCES volatility_forecast_run_summary(volatility_run_id),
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
    start_date TEXT,
    end_date TEXT,
    source_version TEXT,
    seed_id INTEGER,
    record_count INTEGER,
    content_fingerprint TEXT,
    presence_status TEXT NOT NULL CHECK (presence_status IN ('PRESENT', 'MISSING', 'NOT_EVALUATED')),
    PRIMARY KEY (volatility_run_id, dataset_name),
    CHECK ((presence_status = 'PRESENT' AND record_count IS NOT NULL AND record_count >= 0
                AND content_fingerprint IS NOT NULL AND length(content_fingerprint) = 64)
        OR (presence_status IN ('MISSING', 'NOT_EVALUATED')
                AND record_count IS NULL AND content_fingerprint IS NULL))
);

CREATE TABLE IF NOT EXISTS volatility_forecast_weights (
    volatility_run_id TEXT NOT NULL,
    replay_run_id TEXT NOT NULL,
    scenario_index INTEGER NOT NULL,
    previous_date TEXT NOT NULL,
    scenario_date TEXT NOT NULL,
    weight REAL NOT NULL CHECK (weight > 0 AND weight <= 1),
    PRIMARY KEY (volatility_run_id, scenario_index),
    FOREIGN KEY (volatility_run_id, replay_run_id)
        REFERENCES volatility_forecast_run_summary(volatility_run_id, replay_run_id),
    FOREIGN KEY (replay_run_id, scenario_index) REFERENCES pnl_scenarios(run_id, scenario_index)
);

CREATE TABLE IF NOT EXISTS volatility_forecast_factors (
    volatility_run_id TEXT NOT NULL,
    parametric_run_id TEXT NOT NULL,
    factor_id TEXT NOT NULL,
    factor_ordinal INTEGER NOT NULL CHECK (factor_ordinal BETWEEN 1 AND 97),
    factor_type TEXT NOT NULL CHECK (factor_type IN ('COMMODITY', 'FX')),
    market_id TEXT,
    curve_rank INTEGER,
    forecast_variance REAL NOT NULL CHECK (forecast_variance >= 0),
    forecast_volatility REAL NOT NULL CHECK (forecast_volatility >= 0),
    CHECK ((factor_type = 'COMMODITY' AND market_id IS NOT NULL AND curve_rank IS NOT NULL
            AND curve_rank BETWEEN 1 AND 24)
        OR (factor_type = 'FX' AND market_id IS NULL AND curve_rank IS NULL)),
    PRIMARY KEY (volatility_run_id, factor_id),
    UNIQUE (volatility_run_id, factor_ordinal),
    FOREIGN KEY (volatility_run_id, parametric_run_id)
        REFERENCES volatility_forecast_run_summary(volatility_run_id, parametric_run_id),
    FOREIGN KEY (parametric_run_id, factor_id)
        REFERENCES parametric_risk_factors(parametric_run_id, factor_id),
    FOREIGN KEY (parametric_run_id, factor_ordinal)
        REFERENCES parametric_risk_factors(parametric_run_id, factor_ordinal)
);

CREATE TABLE IF NOT EXISTS volatility_forecast_covariance (
    volatility_run_id TEXT NOT NULL,
    factor_ordinal_1 INTEGER NOT NULL,
    factor_ordinal_2 INTEGER NOT NULL,
    forecast_covariance REAL NOT NULL,
    sample_covariance REAL NOT NULL,
    PRIMARY KEY (volatility_run_id, factor_ordinal_1, factor_ordinal_2),
    CHECK (factor_ordinal_1 <= factor_ordinal_2),
    FOREIGN KEY (volatility_run_id, factor_ordinal_1)
        REFERENCES volatility_forecast_factors(volatility_run_id, factor_ordinal),
    FOREIGN KEY (volatility_run_id, factor_ordinal_2)
        REFERENCES volatility_forecast_factors(volatility_run_id, factor_ordinal)
);

CREATE TABLE IF NOT EXISTS volatility_forecast_group_coverage (
    volatility_run_id TEXT NOT NULL,
    parametric_run_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL CHECK (coverage_status IN (
        'FULLY_MEASURED', 'PARTIALLY_MEASURED', 'UNSUPPORTED_ACTIVE',
        'EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE', 'BLOCKED'
    )),
    coverage_policy_version TEXT NOT NULL,
    member_contract_count INTEGER NOT NULL CHECK (member_contract_count >= 0),
    active_risk_bearing_count INTEGER NOT NULL CHECK (active_risk_bearing_count >= 0),
    valued_active_count INTEGER NOT NULL CHECK (valued_active_count >= 0),
    unsupported_active_count INTEGER NOT NULL CHECK (unsupported_active_count >= 0),
    blocked_active_count INTEGER NOT NULL CHECK (blocked_active_count >= 0),
    excluded_inactive_count INTEGER NOT NULL CHECK (excluded_inactive_count >= 0),
    out_of_scope_valued_count INTEGER NOT NULL CHECK (out_of_scope_valued_count >= 0),
    PRIMARY KEY (volatility_run_id, aggregation_level, aggregation_key),
    UNIQUE (volatility_run_id, aggregation_level, aggregation_key, coverage_status),
    FOREIGN KEY (volatility_run_id, parametric_run_id)
        REFERENCES volatility_forecast_run_summary(volatility_run_id, parametric_run_id),
    FOREIGN KEY (parametric_run_id, aggregation_level, aggregation_key, coverage_status)
        REFERENCES parametric_risk_group_coverage(parametric_run_id, aggregation_level, aggregation_key, coverage_status)
);

CREATE TABLE IF NOT EXISTS volatility_forecast_group_volatility (
    volatility_run_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (currency IN ('EUR', 'CHF')),
    forecast_variance REAL,
    forecast_volatility REAL,
    sample_variance REAL,
    sample_volatility REAL,
    PRIMARY KEY (volatility_run_id, aggregation_level, aggregation_key, currency),
    FOREIGN KEY (volatility_run_id, aggregation_level, aggregation_key, coverage_status)
        REFERENCES volatility_forecast_group_coverage(volatility_run_id, aggregation_level, aggregation_key, coverage_status),
    CHECK (
        (coverage_status = 'UNSUPPORTED_ACTIVE' AND forecast_variance IS NULL
            AND forecast_volatility IS NULL AND sample_variance IS NULL AND sample_volatility IS NULL)
        OR (coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED')
            AND forecast_variance IS NOT NULL AND forecast_variance >= 0
            AND forecast_volatility IS NOT NULL AND forecast_volatility >= 0
            AND sample_variance IS NOT NULL AND sample_variance >= 0
            AND sample_volatility IS NOT NULL AND sample_volatility >= 0)
        OR (coverage_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND forecast_variance IS NOT NULL AND forecast_variance = 0
            AND forecast_volatility IS NOT NULL AND forecast_volatility = 0
            AND sample_variance IS NOT NULL AND sample_variance = 0
            AND sample_volatility IS NOT NULL AND sample_volatility = 0)
    )
);

CREATE TABLE IF NOT EXISTS volatility_forecast_control_results (
    volatility_run_id TEXT NOT NULL REFERENCES volatility_forecast_run_summary(volatility_run_id),
    control_name TEXT NOT NULL CHECK (control_name IN (
        'source_run_eligibility', 'source_coverage_reconciliation', 'input_provenance_integrity',
        'scenario_date_completeness', 'factor_return_integrity', 'factor_identity_reconciliation',
        'ewma_weight_reconciliation', 'ewma_estimator_reconciliation', 'covariance_psd_integrity',
        'factor_volatility_reconciliation', 'group_coverage_reconciliation',
        'group_sensitivity_reconciliation', 'group_volatility_reconciliation', 'output_reconciliation'
    )),
    severity TEXT NOT NULL CHECK (severity = 'BLOCKING'),
    status TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL')),
    expected_value TEXT NOT NULL,
    observed_value TEXT NOT NULL,
    exception_message TEXT,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (volatility_run_id, control_name),
    CHECK ((status = 'PASS' AND exception_message IS NULL)
        OR (status = 'FAIL' AND exception_message IS NOT NULL))
);

CREATE TRIGGER IF NOT EXISTS trg_volatility_starts_running
BEFORE INSERT ON volatility_forecast_run_summary
WHEN NEW.run_status <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Forecast runs must start in RUNNING state'); END;

CREATE TRIGGER IF NOT EXISTS trg_volatility_terminal
BEFORE UPDATE ON volatility_forecast_run_summary
WHEN OLD.run_status IN ('SUCCESS', 'FAILED')
BEGIN SELECT RAISE(ABORT, 'Completed forecast runs are immutable'); END;

CREATE TRIGGER IF NOT EXISTS trg_volatility_factor_identity
BEFORE INSERT ON volatility_forecast_factors
WHEN NOT EXISTS (
    SELECT 1 FROM parametric_risk_factors f WHERE f.parametric_run_id = NEW.parametric_run_id
        AND f.factor_id = NEW.factor_id AND f.factor_ordinal = NEW.factor_ordinal
        AND f.factor_type = NEW.factor_type AND f.market_id IS NEW.market_id
        AND f.curve_rank IS NEW.curve_rank
)
BEGIN SELECT RAISE(ABORT, 'Factor identity and ordinal differ from Stage 5D'); END;

CREATE TRIGGER IF NOT EXISTS trg_volatility_weight_dates
BEFORE INSERT ON volatility_forecast_weights
WHEN NOT EXISTS (
    SELECT 1 FROM pnl_scenarios s WHERE s.run_id = NEW.replay_run_id
        AND s.scenario_index = NEW.scenario_index
        AND s.previous_date = NEW.previous_date AND s.scenario_date = NEW.scenario_date
)
BEGIN SELECT RAISE(ABORT, 'Forecast scenario dates differ from replay'); END;

CREATE TRIGGER IF NOT EXISTS trg_volatility_coverage_matches
BEFORE INSERT ON volatility_forecast_group_coverage
WHEN NOT EXISTS (
    SELECT 1 FROM parametric_risk_group_coverage s
    WHERE s.parametric_run_id = NEW.parametric_run_id AND s.aggregation_level = NEW.aggregation_level
      AND s.aggregation_key = NEW.aggregation_key AND s.coverage_status = NEW.coverage_status
      AND s.coverage_policy_version = NEW.coverage_policy_version
      AND s.member_contract_count = NEW.member_contract_count
      AND s.active_risk_bearing_count = NEW.active_risk_bearing_count
      AND s.valued_active_count = NEW.valued_active_count
      AND s.unsupported_active_count = NEW.unsupported_active_count
      AND s.blocked_active_count = NEW.blocked_active_count
      AND s.excluded_inactive_count = NEW.excluded_inactive_count
      AND s.out_of_scope_valued_count = NEW.out_of_scope_valued_count
)
BEGIN SELECT RAISE(ABORT, 'Forecast coverage differs from Stage 5D'); END;

CREATE TRIGGER IF NOT EXISTS trg_volatility_success
BEFORE UPDATE OF run_status ON volatility_forecast_run_summary
WHEN NEW.run_status = 'SUCCESS' AND (
    NOT EXISTS (SELECT 1 FROM parametric_risk_run_summary p
        WHERE p.parametric_run_id = NEW.parametric_run_id AND p.run_status = 'SUCCESS'
          AND p.is_reconciled = 1 AND p.coverage_status = NEW.coverage_status
          AND p.valuation_run_id = NEW.valuation_run_id AND p.exposure_run_id = NEW.exposure_run_id
          AND p.replay_run_id = NEW.replay_run_id AND p.historical_risk_run_id = NEW.historical_risk_run_id
          AND p.valuation_date = NEW.forecast_as_of_date)
    OR (SELECT COUNT(*) FROM volatility_forecast_inputs WHERE volatility_run_id = NEW.volatility_run_id AND presence_status = 'PRESENT') <> 36
    OR (SELECT COUNT(*) FROM volatility_forecast_weights WHERE volatility_run_id = NEW.volatility_run_id) <> 782
    OR (SELECT COUNT(*) FROM volatility_forecast_factors WHERE volatility_run_id = NEW.volatility_run_id) <> 97
    OR (SELECT COUNT(*) FROM volatility_forecast_covariance WHERE volatility_run_id = NEW.volatility_run_id) <> 4753
    OR (SELECT COUNT(*) FROM volatility_forecast_group_coverage WHERE volatility_run_id = NEW.volatility_run_id AND coverage_status <> 'BLOCKED') <> 18
    OR EXISTS (SELECT 1 FROM volatility_forecast_group_coverage WHERE volatility_run_id = NEW.volatility_run_id AND coverage_status = 'BLOCKED')
    OR (SELECT COUNT(*) FROM volatility_forecast_group_volatility WHERE volatility_run_id = NEW.volatility_run_id) <> 36
    OR (SELECT COUNT(*) FROM volatility_forecast_control_results WHERE volatility_run_id = NEW.volatility_run_id AND status = 'PASS') <> 14
    OR EXISTS (SELECT 1 FROM volatility_forecast_control_results WHERE volatility_run_id = NEW.volatility_run_id AND status = 'FAIL')
)
BEGIN SELECT RAISE(ABORT, 'Forecast success requires complete reconciled outputs'); END;

CREATE TRIGGER IF NOT EXISTS trg_volatility_failed_no_results
BEFORE UPDATE OF run_status ON volatility_forecast_run_summary
WHEN NEW.run_status = 'FAILED' AND (
    EXISTS (SELECT 1 FROM volatility_forecast_weights WHERE volatility_run_id = NEW.volatility_run_id)
    OR EXISTS (SELECT 1 FROM volatility_forecast_factors WHERE volatility_run_id = NEW.volatility_run_id)
    OR EXISTS (SELECT 1 FROM volatility_forecast_covariance WHERE volatility_run_id = NEW.volatility_run_id)
    OR EXISTS (SELECT 1 FROM volatility_forecast_group_coverage WHERE volatility_run_id = NEW.volatility_run_id)
    OR EXISTS (SELECT 1 FROM volatility_forecast_group_volatility WHERE volatility_run_id = NEW.volatility_run_id)
)
BEGIN SELECT RAISE(ABORT, 'Failed forecasts cannot retain outputs'); END;

CREATE TRIGGER IF NOT EXISTS trg_volatility_weights_running BEFORE INSERT ON volatility_forecast_weights
WHEN (SELECT run_status FROM volatility_forecast_run_summary WHERE volatility_run_id = NEW.volatility_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Forecast output requires a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_factors_running BEFORE INSERT ON volatility_forecast_factors
WHEN (SELECT run_status FROM volatility_forecast_run_summary WHERE volatility_run_id = NEW.volatility_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Forecast output requires a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_covariance_running BEFORE INSERT ON volatility_forecast_covariance
WHEN (SELECT run_status FROM volatility_forecast_run_summary WHERE volatility_run_id = NEW.volatility_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Forecast output requires a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_coverage_running BEFORE INSERT ON volatility_forecast_group_coverage
WHEN (SELECT run_status FROM volatility_forecast_run_summary WHERE volatility_run_id = NEW.volatility_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Forecast output requires a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_group_running BEFORE INSERT ON volatility_forecast_group_volatility
WHEN (SELECT run_status FROM volatility_forecast_run_summary WHERE volatility_run_id = NEW.volatility_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Forecast output requires a running run'); END;

CREATE TRIGGER IF NOT EXISTS trg_volatility_inputs_running BEFORE INSERT ON volatility_forecast_inputs
WHEN (SELECT run_status FROM volatility_forecast_run_summary WHERE volatility_run_id = NEW.volatility_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Forecast input requires a running run'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_controls_running BEFORE INSERT ON volatility_forecast_control_results
WHEN (SELECT run_status FROM volatility_forecast_run_summary WHERE volatility_run_id = NEW.volatility_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Forecast control requires a running run'); END;

CREATE TRIGGER IF NOT EXISTS trg_volatility_inputs_no_update BEFORE UPDATE ON volatility_forecast_inputs
BEGIN SELECT RAISE(ABORT, 'Forecast inputs are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_inputs_no_delete BEFORE DELETE ON volatility_forecast_inputs
WHEN (SELECT run_status FROM volatility_forecast_run_summary WHERE volatility_run_id = OLD.volatility_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed forecast inputs are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_controls_no_update BEFORE UPDATE ON volatility_forecast_control_results
BEGIN SELECT RAISE(ABORT, 'Forecast controls are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_controls_no_delete BEFORE DELETE ON volatility_forecast_control_results
WHEN (SELECT run_status FROM volatility_forecast_run_summary WHERE volatility_run_id = OLD.volatility_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed forecast controls are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_weights_no_update BEFORE UPDATE ON volatility_forecast_weights
BEGIN SELECT RAISE(ABORT, 'Forecast weights are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_weights_no_delete BEFORE DELETE ON volatility_forecast_weights
WHEN (SELECT run_status FROM volatility_forecast_run_summary WHERE volatility_run_id = OLD.volatility_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed forecast weights are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_factors_no_update BEFORE UPDATE ON volatility_forecast_factors
BEGIN SELECT RAISE(ABORT, 'Forecast factors are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_factors_no_delete BEFORE DELETE ON volatility_forecast_factors
WHEN (SELECT run_status FROM volatility_forecast_run_summary WHERE volatility_run_id = OLD.volatility_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed forecast factors are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_covariance_no_update BEFORE UPDATE ON volatility_forecast_covariance
BEGIN SELECT RAISE(ABORT, 'Forecast covariances are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_covariance_no_delete BEFORE DELETE ON volatility_forecast_covariance
WHEN (SELECT run_status FROM volatility_forecast_run_summary WHERE volatility_run_id = OLD.volatility_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed forecast covariances are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_coverage_no_update BEFORE UPDATE ON volatility_forecast_group_coverage
BEGIN SELECT RAISE(ABORT, 'Forecast coverage is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_coverage_no_delete BEFORE DELETE ON volatility_forecast_group_coverage
WHEN (SELECT run_status FROM volatility_forecast_run_summary WHERE volatility_run_id = OLD.volatility_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed forecast coverage is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_group_no_update BEFORE UPDATE ON volatility_forecast_group_volatility
BEGIN SELECT RAISE(ABORT, 'Forecast results are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_volatility_group_no_delete BEFORE DELETE ON volatility_forecast_group_volatility
WHEN (SELECT run_status FROM volatility_forecast_run_summary WHERE volatility_run_id = OLD.volatility_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed forecast results are immutable'); END;

CREATE VIEW IF NOT EXISTS volatility_forecast_factor_reporting AS
SELECT f.*, c.sample_covariance AS sample_variance, s.forecast_as_of_date,
       s.forecast_horizon, s.forecast_horizon_unit, s.decay_lambda
FROM volatility_forecast_factors f
JOIN volatility_forecast_run_summary s USING (volatility_run_id)
JOIN volatility_forecast_covariance c ON c.volatility_run_id = f.volatility_run_id
    AND c.factor_ordinal_1 = f.factor_ordinal AND c.factor_ordinal_2 = f.factor_ordinal
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS volatility_forecast_covariance_reporting AS
SELECT c.*, f1.factor_id AS factor_id_1, f1.factor_type AS factor_type_1,
       f1.market_id AS market_id_1, f1.curve_rank AS curve_rank_1,
       f2.factor_id AS factor_id_2, f2.factor_type AS factor_type_2,
       f2.market_id AS market_id_2, f2.curve_rank AS curve_rank_2,
       s.forecast_as_of_date, s.forecast_horizon, s.forecast_horizon_unit, s.decay_lambda
FROM volatility_forecast_covariance c JOIN volatility_forecast_run_summary s USING (volatility_run_id)
JOIN volatility_forecast_factors f1 ON f1.volatility_run_id = c.volatility_run_id AND f1.factor_ordinal = c.factor_ordinal_1
JOIN volatility_forecast_factors f2 ON f2.volatility_run_id = c.volatility_run_id AND f2.factor_ordinal = c.factor_ordinal_2
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS volatility_forecast_group_reporting AS
SELECT g.*, c.member_contract_count, c.active_risk_bearing_count, c.valued_active_count,
       c.unsupported_active_count, c.blocked_active_count, c.excluded_inactive_count,
       c.out_of_scope_valued_count, s.forecast_as_of_date, s.forecast_horizon,
       s.forecast_horizon_unit, s.decay_lambda
FROM volatility_forecast_group_volatility g
JOIN volatility_forecast_group_coverage c USING (volatility_run_id, aggregation_level, aggregation_key, coverage_status)
JOIN volatility_forecast_run_summary s USING (volatility_run_id)
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS volatility_forecast_run_reconciliation AS
WITH counts AS (
    SELECT s.*,
        (SELECT COUNT(*) FROM volatility_forecast_inputs i WHERE i.volatility_run_id = s.volatility_run_id) AS input_count,
        (SELECT COUNT(*) FROM volatility_forecast_weights w WHERE w.volatility_run_id = s.volatility_run_id) AS weight_count,
        (SELECT COUNT(*) FROM volatility_forecast_factors f WHERE f.volatility_run_id = s.volatility_run_id) AS factor_count,
        (SELECT COUNT(*) FROM volatility_forecast_covariance c WHERE c.volatility_run_id = s.volatility_run_id) AS covariance_count,
        (SELECT COUNT(*) FROM volatility_forecast_group_coverage g WHERE g.volatility_run_id = s.volatility_run_id) AS group_count,
        (SELECT COUNT(*) FROM volatility_forecast_group_volatility g WHERE g.volatility_run_id = s.volatility_run_id) AS result_count,
        (SELECT COUNT(*) FROM volatility_forecast_control_results c WHERE c.volatility_run_id = s.volatility_run_id) AS control_count,
        (SELECT COUNT(*) FROM volatility_forecast_control_results c WHERE c.volatility_run_id = s.volatility_run_id AND c.status = 'FAIL') AS failed_control_count
    FROM volatility_forecast_run_summary s
)
SELECT counts.*, CASE
    WHEN run_status = 'SUCCESS' AND input_count = 36 AND weight_count = 782 AND factor_count = 97
        AND covariance_count = 4753 AND group_count = 18 AND result_count = 36
        AND control_count = 14 AND failed_control_count = 0 AND is_reconciled = 1 THEN 1
    WHEN run_status = 'FAILED' AND input_count = 36 AND weight_count = 0 AND factor_count = 0
        AND covariance_count = 0 AND group_count = 0 AND result_count = 0 AND control_count = 14
        AND failed_control_count = blocking_control_count AND blocking_control_count > 0 AND is_reconciled = 0 THEN 1
    ELSE 0 END AS counts_reconcile
FROM counts;
