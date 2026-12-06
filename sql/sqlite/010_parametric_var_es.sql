PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS parametric_risk_run_summary (
    parametric_run_id TEXT PRIMARY KEY CHECK (length(trim(parametric_run_id)) > 0),
    requested_valuation_run_id TEXT NOT NULL,
    requested_exposure_run_id TEXT NOT NULL,
    requested_replay_run_id TEXT NOT NULL,
    requested_historical_risk_run_id TEXT NOT NULL,
    valuation_run_id TEXT REFERENCES valuation_runs(run_id),
    exposure_run_id TEXT REFERENCES exposure_run_summary(run_id),
    replay_run_id TEXT REFERENCES pnl_run_summary(run_id),
    historical_risk_run_id TEXT REFERENCES historical_risk_run_summary(run_id),
    configuration_version TEXT NOT NULL CHECK (configuration_version = 'stage5d-1.0'),
    configuration_hash TEXT NOT NULL CHECK (length(configuration_hash) = 64),
    risk_method TEXT NOT NULL DEFAULT 'DELTA_NORMAL' CHECK (risk_method = 'DELTA_NORMAL'),
    covariance_method TEXT NOT NULL DEFAULT 'CENTERED_SAMPLE_N_MINUS_ONE'
        CHECK (covariance_method = 'CENTERED_SAMPLE_N_MINUS_ONE'),
    expected_pnl TEXT NOT NULL DEFAULT 'ZERO' CHECK (expected_pnl = 'ZERO'),
    loss_sign_convention TEXT NOT NULL DEFAULT 'LOSS_POSITIVE' CHECK (loss_sign_convention = 'LOSS_POSITIVE'),
    valuation_date TEXT NOT NULL,
    historical_start_date TEXT NOT NULL,
    historical_end_date TEXT NOT NULL,
    scenario_count INTEGER NOT NULL DEFAULT 0 CHECK (scenario_count >= 0),
    aggregation_group_count INTEGER NOT NULL DEFAULT 0 CHECK (aggregation_group_count >= 0),
    result_count INTEGER NOT NULL DEFAULT 0 CHECK (result_count >= 0),
    rerun_version INTEGER NOT NULL CHECK (rerun_version >= 0),
    rerun_reason TEXT,
    run_status TEXT NOT NULL CHECK (run_status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    coverage_status TEXT CHECK (coverage_status IN ('FULL', 'PARTIAL', 'FAILED')),
    started_at TEXT NOT NULL,
    completed_at TEXT,
    blocking_control_count INTEGER NOT NULL DEFAULT 0 CHECK (blocking_control_count >= 0),
    is_reconciled INTEGER NOT NULL DEFAULT 0 CHECK (is_reconciled IN (0, 1)),
    CHECK (rerun_version = 0 OR (rerun_reason IS NOT NULL AND length(trim(rerun_reason)) > 0)),
    CHECK (valuation_run_id IS NULL OR valuation_run_id = requested_valuation_run_id),
    CHECK (exposure_run_id IS NULL OR exposure_run_id = requested_exposure_run_id),
    CHECK (replay_run_id IS NULL OR replay_run_id = requested_replay_run_id),
    CHECK (historical_risk_run_id IS NULL OR historical_risk_run_id = requested_historical_risk_run_id),
    CHECK (historical_start_date <= historical_end_date),
    CHECK (parametric_run_id <> requested_valuation_run_id
        AND parametric_run_id <> requested_exposure_run_id
        AND parametric_run_id <> requested_replay_run_id
        AND parametric_run_id <> requested_historical_risk_run_id),
    CHECK (
        (run_status = 'RUNNING' AND coverage_status IS NULL AND completed_at IS NULL
            AND is_reconciled = 0)
        OR (run_status = 'FAILED' AND coverage_status IS NOT NULL AND coverage_status = 'FAILED'
            AND completed_at IS NOT NULL AND blocking_control_count > 0 AND is_reconciled = 0
            AND scenario_count = 0 AND aggregation_group_count = 0 AND result_count = 0)
        OR (run_status = 'SUCCESS' AND coverage_status IS NOT NULL AND coverage_status IN ('FULL', 'PARTIAL')
            AND completed_at IS NOT NULL AND blocking_control_count = 0 AND is_reconciled = 1
            AND valuation_run_id IS NOT NULL AND exposure_run_id IS NOT NULL
            AND replay_run_id IS NOT NULL AND historical_risk_run_id IS NOT NULL
            AND valuation_run_id = exposure_run_id AND valuation_run_id = replay_run_id
            AND valuation_run_id = historical_risk_run_id
            AND scenario_count = 782 AND aggregation_group_count = 18 AND result_count = 72)
    ),
    UNIQUE (parametric_run_id, replay_run_id),
    UNIQUE (parametric_run_id, historical_risk_run_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_parametric_execution
ON parametric_risk_run_summary (
    requested_valuation_run_id, requested_exposure_run_id, requested_replay_run_id,
    requested_historical_risk_run_id, configuration_hash, rerun_version
) WHERE run_status IN ('RUNNING', 'SUCCESS');

CREATE TABLE IF NOT EXISTS parametric_risk_inputs (
    parametric_run_id TEXT NOT NULL REFERENCES parametric_risk_run_summary(parametric_run_id),
    dataset_name TEXT NOT NULL CHECK (dataset_name IN (
        'run_manifest', 'valuation_runs', 'valuation_run_summary', 'valuation_run_inputs',
        'validation_results', 'valuation_contract_results', 'valuation_delivery_results',
        'contracts', 'exposure_run_summary', 'contract_exposures', 'exposure_aggregations',
        'exposure_control_results', 'pnl_run_summary', 'pnl_run_inputs', 'pnl_scenarios',
        'contract_pnl_results', 'pnl_aggregations', 'pnl_control_results',
        'historical_risk_run_summary', 'historical_risk_inputs', 'historical_risk_group_coverage',
        'historical_risk_control_results', 'calendar', 'forward_curves', 'fx_rates', 'markets'
    )),
    source_run_id TEXT,
    selection_scope TEXT NOT NULL CHECK (length(trim(selection_scope)) > 0),
    start_date TEXT,
    end_date TEXT,
    source_version TEXT,
    seed_id INTEGER,
    record_count INTEGER,
    content_fingerprint TEXT,
    presence_status TEXT NOT NULL CHECK (presence_status IN ('PRESENT', 'MISSING')),
    PRIMARY KEY (parametric_run_id, dataset_name),
    CHECK (
        (presence_status = 'PRESENT' AND record_count IS NOT NULL AND record_count >= 0
            AND content_fingerprint IS NOT NULL AND length(content_fingerprint) = 64)
        OR (presence_status = 'MISSING' AND record_count IS NULL AND content_fingerprint IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS parametric_risk_factors (
    parametric_run_id TEXT NOT NULL REFERENCES parametric_risk_run_summary(parametric_run_id),
    factor_id TEXT NOT NULL,
    factor_ordinal INTEGER NOT NULL CHECK (factor_ordinal BETWEEN 1 AND 97),
    factor_type TEXT NOT NULL CHECK (factor_type IN ('COMMODITY', 'FX')),
    market_id TEXT REFERENCES markets(market_id),
    curve_rank INTEGER,
    base_value REAL NOT NULL CHECK (base_value > 0),
    mean_return REAL NOT NULL,
    PRIMARY KEY (parametric_run_id, factor_id),
    UNIQUE (parametric_run_id, factor_ordinal),
    CHECK ((factor_type = 'COMMODITY' AND market_id IS NOT NULL AND curve_rank BETWEEN 1 AND 24)
        OR (factor_type = 'FX' AND market_id IS NULL AND curve_rank IS NULL))
);

CREATE TABLE IF NOT EXISTS parametric_factor_covariance (
    parametric_run_id TEXT NOT NULL,
    factor_ordinal_1 INTEGER NOT NULL,
    factor_ordinal_2 INTEGER NOT NULL,
    covariance REAL NOT NULL,
    PRIMARY KEY (parametric_run_id, factor_ordinal_1, factor_ordinal_2),
    CHECK (factor_ordinal_1 <= factor_ordinal_2),
    FOREIGN KEY (parametric_run_id, factor_ordinal_1)
        REFERENCES parametric_risk_factors(parametric_run_id, factor_ordinal),
    FOREIGN KEY (parametric_run_id, factor_ordinal_2)
        REFERENCES parametric_risk_factors(parametric_run_id, factor_ordinal)
);

CREATE TABLE IF NOT EXISTS parametric_risk_group_coverage (
    parametric_run_id TEXT NOT NULL,
    historical_risk_run_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL CHECK (coverage_status IN (
        'FULLY_MEASURED', 'PARTIALLY_MEASURED', 'UNSUPPORTED_ACTIVE',
        'EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE', 'BLOCKED'
    )),
    coverage_policy_version TEXT NOT NULL CHECK (coverage_policy_version = 'stage5c-coverage-1.0'),
    member_contract_count INTEGER NOT NULL CHECK (member_contract_count >= 0),
    active_risk_bearing_count INTEGER NOT NULL CHECK (active_risk_bearing_count >= 0),
    valued_active_count INTEGER NOT NULL CHECK (valued_active_count >= 0),
    unsupported_active_count INTEGER NOT NULL CHECK (unsupported_active_count >= 0),
    blocked_active_count INTEGER NOT NULL CHECK (blocked_active_count >= 0),
    excluded_inactive_count INTEGER NOT NULL CHECK (excluded_inactive_count >= 0),
    out_of_scope_valued_count INTEGER NOT NULL CHECK (out_of_scope_valued_count >= 0),
    PRIMARY KEY (parametric_run_id, aggregation_level, aggregation_key),
    UNIQUE (parametric_run_id, aggregation_level, aggregation_key, coverage_status),
    FOREIGN KEY (parametric_run_id, historical_risk_run_id)
        REFERENCES parametric_risk_run_summary(parametric_run_id, historical_risk_run_id),
    FOREIGN KEY (historical_risk_run_id, aggregation_level, aggregation_key)
        REFERENCES historical_risk_group_coverage(run_id, aggregation_level, aggregation_key)
);

CREATE TABLE IF NOT EXISTS parametric_group_sensitivities (
    parametric_run_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL,
    factor_id TEXT NOT NULL,
    signed_mwh REAL,
    coefficient_eur REAL,
    coefficient_chf REAL,
    PRIMARY KEY (parametric_run_id, aggregation_level, aggregation_key, factor_id),
    FOREIGN KEY (parametric_run_id, factor_id)
        REFERENCES parametric_risk_factors(parametric_run_id, factor_id),
    FOREIGN KEY (parametric_run_id, aggregation_level, aggregation_key, coverage_status)
        REFERENCES parametric_risk_group_coverage(parametric_run_id, aggregation_level, aggregation_key, coverage_status),
    CHECK (
        (coverage_status = 'UNSUPPORTED_ACTIVE' AND coefficient_eur IS NULL
            AND coefficient_chf IS NULL AND signed_mwh IS NULL)
        OR (coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED')
            AND coefficient_eur IS NOT NULL AND coefficient_chf IS NOT NULL
            AND ((factor_id = 'EUR_CHF' AND signed_mwh IS NULL AND coefficient_eur = 0)
                OR (factor_id <> 'EUR_CHF' AND signed_mwh IS NOT NULL)))
        OR (coverage_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND coefficient_eur IS NOT NULL AND coefficient_eur = 0
            AND coefficient_chf IS NOT NULL AND coefficient_chf = 0
            AND ((factor_id = 'EUR_CHF' AND signed_mwh IS NULL)
                OR (factor_id <> 'EUR_CHF' AND signed_mwh IS NOT NULL AND signed_mwh = 0)))
    )
);

CREATE TABLE IF NOT EXISTS parametric_var_es (
    parametric_run_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (currency IN ('EUR', 'CHF')),
    confidence_level REAL NOT NULL CHECK (confidence_level IN (0.95, 0.99)),
    observation_count INTEGER NOT NULL CHECK (observation_count = 782),
    variance REAL,
    standard_deviation REAL,
    value_at_risk_loss REAL,
    expected_shortfall_loss REAL,
    var_boundary_pnl REAL,
    es_tail_mean_pnl REAL,
    PRIMARY KEY (parametric_run_id, aggregation_level, aggregation_key, currency, confidence_level),
    FOREIGN KEY (parametric_run_id, aggregation_level, aggregation_key, coverage_status)
        REFERENCES parametric_risk_group_coverage(parametric_run_id, aggregation_level, aggregation_key, coverage_status),
    CHECK (
        (coverage_status = 'UNSUPPORTED_ACTIVE' AND variance IS NULL
            AND standard_deviation IS NULL AND value_at_risk_loss IS NULL
            AND expected_shortfall_loss IS NULL AND var_boundary_pnl IS NULL
            AND es_tail_mean_pnl IS NULL)
        OR (coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED')
            AND variance IS NOT NULL AND variance >= 0
            AND standard_deviation IS NOT NULL AND standard_deviation >= 0
            AND value_at_risk_loss IS NOT NULL AND value_at_risk_loss >= 0
            AND expected_shortfall_loss IS NOT NULL AND expected_shortfall_loss >= value_at_risk_loss
            AND var_boundary_pnl IS NOT NULL AND var_boundary_pnl = -value_at_risk_loss
            AND es_tail_mean_pnl IS NOT NULL AND es_tail_mean_pnl = -expected_shortfall_loss)
        OR (coverage_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND variance IS NOT NULL AND variance = 0
            AND standard_deviation IS NOT NULL AND standard_deviation = 0
            AND value_at_risk_loss IS NOT NULL AND value_at_risk_loss = 0
            AND expected_shortfall_loss IS NOT NULL AND expected_shortfall_loss = 0
            AND var_boundary_pnl IS NOT NULL AND var_boundary_pnl = 0
            AND es_tail_mean_pnl IS NOT NULL AND es_tail_mean_pnl = 0)
    )
);

CREATE TABLE IF NOT EXISTS parametric_interaction_scenarios (
    parametric_run_id TEXT NOT NULL,
    replay_run_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL,
    scenario_index INTEGER NOT NULL,
    exact_chf REAL,
    linear_chf REAL,
    interaction_chf REAL,
    residual_chf REAL,
    PRIMARY KEY (parametric_run_id, aggregation_level, aggregation_key, scenario_index),
    FOREIGN KEY (parametric_run_id, replay_run_id)
        REFERENCES parametric_risk_run_summary(parametric_run_id, replay_run_id),
    FOREIGN KEY (replay_run_id, scenario_index) REFERENCES pnl_scenarios(run_id, scenario_index),
    FOREIGN KEY (parametric_run_id, aggregation_level, aggregation_key, coverage_status)
        REFERENCES parametric_risk_group_coverage(parametric_run_id, aggregation_level, aggregation_key, coverage_status),
    CHECK (
        (coverage_status = 'UNSUPPORTED_ACTIVE' AND exact_chf IS NULL
            AND linear_chf IS NULL AND interaction_chf IS NULL AND residual_chf IS NULL)
        OR (coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED')
            AND exact_chf IS NOT NULL AND linear_chf IS NOT NULL
            AND interaction_chf IS NOT NULL AND residual_chf IS NOT NULL)
        OR (coverage_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND exact_chf IS NOT NULL AND exact_chf = 0 AND linear_chf IS NOT NULL AND linear_chf = 0
            AND interaction_chf IS NOT NULL AND interaction_chf = 0
            AND residual_chf IS NOT NULL AND residual_chf = 0)
    )
);

CREATE TABLE IF NOT EXISTS parametric_interaction_summary (
    parametric_run_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL,
    scenario_count INTEGER NOT NULL CHECK (scenario_count = 782),
    evaluated_count INTEGER NOT NULL CHECK (evaluated_count IN (0, 782)),
    mean_interaction REAL,
    std_interaction REAL,
    max_abs_interaction REAL,
    variance_exact REAL,
    variance_linear REAL,
    variance_interaction REAL,
    covariance_linear_interaction REAL,
    PRIMARY KEY (parametric_run_id, aggregation_level, aggregation_key),
    FOREIGN KEY (parametric_run_id, aggregation_level, aggregation_key, coverage_status)
        REFERENCES parametric_risk_group_coverage(parametric_run_id, aggregation_level, aggregation_key, coverage_status),
    CHECK (
        (coverage_status = 'UNSUPPORTED_ACTIVE' AND evaluated_count = 0
            AND mean_interaction IS NULL AND std_interaction IS NULL AND max_abs_interaction IS NULL
            AND variance_exact IS NULL AND variance_linear IS NULL AND variance_interaction IS NULL
            AND covariance_linear_interaction IS NULL)
        OR (coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED')
            AND evaluated_count = 782 AND mean_interaction IS NOT NULL AND std_interaction IS NOT NULL
            AND max_abs_interaction IS NOT NULL AND variance_exact IS NOT NULL AND variance_linear IS NOT NULL
            AND variance_interaction IS NOT NULL AND covariance_linear_interaction IS NOT NULL)
        OR (coverage_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND evaluated_count = 782 AND mean_interaction IS NOT NULL AND mean_interaction = 0
            AND std_interaction IS NOT NULL AND std_interaction = 0
            AND max_abs_interaction IS NOT NULL AND max_abs_interaction = 0
            AND variance_exact IS NOT NULL AND variance_exact = 0
            AND variance_linear IS NOT NULL AND variance_linear = 0
            AND variance_interaction IS NOT NULL AND variance_interaction = 0
            AND covariance_linear_interaction IS NOT NULL AND covariance_linear_interaction = 0)
    )
);

CREATE TABLE IF NOT EXISTS parametric_risk_control_results (
    parametric_run_id TEXT NOT NULL REFERENCES parametric_risk_run_summary(parametric_run_id),
    control_name TEXT NOT NULL CHECK (control_name IN (
        'source_run_eligibility', 'source_coverage_reconciliation', 'input_provenance_integrity',
        'scenario_factor_panel', 'base_market_mapping', 'valuation_exposure_reconciliation',
        'sensitivity_reconciliation', 'sample_covariance_integrity', 'linearized_replay_reconciliation',
        'interaction_reconciliation', 'var_es_formula_reconciliation', 'output_coverage_reconciliation'
    )),
    severity TEXT NOT NULL CHECK (severity = 'BLOCKING'),
    status TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL')),
    expected_value TEXT NOT NULL,
    observed_value TEXT NOT NULL,
    exception_message TEXT,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (parametric_run_id, control_name),
    CHECK ((status = 'PASS' AND exception_message IS NULL)
        OR (status = 'FAIL' AND exception_message IS NOT NULL))
);

CREATE TRIGGER IF NOT EXISTS trg_parametric_run_starts_running
BEFORE INSERT ON parametric_risk_run_summary
WHEN NEW.run_status <> 'RUNNING'
BEGIN
    SELECT RAISE(ABORT, 'Parametric runs must start in RUNNING state');
END;

CREATE TRIGGER IF NOT EXISTS trg_parametric_terminal_run_status
BEFORE UPDATE OF run_status ON parametric_risk_run_summary
WHEN OLD.run_status IN ('SUCCESS', 'FAILED') AND NEW.run_status <> OLD.run_status
BEGIN
    SELECT RAISE(ABORT, 'Completed parametric run status is immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_parametric_coverage_matches_source
BEFORE INSERT ON parametric_risk_group_coverage
WHEN NOT EXISTS (
    SELECT 1 FROM historical_risk_group_coverage AS source
    WHERE source.run_id = NEW.historical_risk_run_id
        AND source.aggregation_level = NEW.aggregation_level
        AND source.aggregation_key = NEW.aggregation_key
        AND source.coverage_status = NEW.coverage_status
        AND source.coverage_policy_version = NEW.coverage_policy_version
        AND source.member_contract_count = NEW.member_contract_count
        AND source.active_risk_bearing_count = NEW.active_risk_bearing_count
        AND source.valued_active_count = NEW.valued_active_count
        AND source.unsupported_active_count = NEW.unsupported_active_count
        AND source.blocked_active_count = NEW.blocked_active_count
        AND source.excluded_inactive_count = NEW.excluded_inactive_count
        AND source.out_of_scope_valued_count = NEW.out_of_scope_valued_count
)
BEGIN
    SELECT RAISE(ABORT, 'Parametric coverage must match historical source');
END;

CREATE TRIGGER IF NOT EXISTS trg_parametric_no_failed_results
BEFORE UPDATE OF run_status ON parametric_risk_run_summary
WHEN NEW.run_status = 'FAILED' AND (
    EXISTS (SELECT 1 FROM parametric_var_es WHERE parametric_run_id = NEW.parametric_run_id)
    OR EXISTS (SELECT 1 FROM parametric_interaction_scenarios WHERE parametric_run_id = NEW.parametric_run_id)
    OR EXISTS (SELECT 1 FROM parametric_interaction_summary WHERE parametric_run_id = NEW.parametric_run_id)
)
BEGIN
    SELECT RAISE(ABORT, 'Failed parametric runs cannot retain risk or diagnostics');
END;

CREATE TRIGGER IF NOT EXISTS trg_parametric_result_requires_running
BEFORE INSERT ON parametric_var_es
WHEN NOT EXISTS (
    SELECT 1 FROM parametric_risk_run_summary
    WHERE parametric_run_id = NEW.parametric_run_id AND run_status = 'RUNNING'
)
BEGIN
    SELECT RAISE(ABORT, 'Parametric results require a running run');
END;

CREATE TRIGGER IF NOT EXISTS trg_parametric_diagnostic_requires_running
BEFORE INSERT ON parametric_interaction_scenarios
WHEN NOT EXISTS (
    SELECT 1 FROM parametric_risk_run_summary
    WHERE parametric_run_id = NEW.parametric_run_id AND run_status = 'RUNNING'
)
BEGIN
    SELECT RAISE(ABORT, 'Parametric diagnostics require a running run');
END;

CREATE TRIGGER IF NOT EXISTS trg_parametric_diagnostic_summary_requires_running
BEFORE INSERT ON parametric_interaction_summary
WHEN NOT EXISTS (
    SELECT 1 FROM parametric_risk_run_summary
    WHERE parametric_run_id = NEW.parametric_run_id AND run_status = 'RUNNING'
)
BEGIN
    SELECT RAISE(ABORT, 'Parametric diagnostics require a running run');
END;

CREATE TRIGGER IF NOT EXISTS trg_parametric_success_reconciles
BEFORE UPDATE OF run_status ON parametric_risk_run_summary
WHEN NEW.run_status = 'SUCCESS' AND (
    (SELECT COUNT(*) FROM parametric_risk_inputs WHERE parametric_run_id = NEW.parametric_run_id AND presence_status = 'PRESENT') <> 26
    OR (SELECT COUNT(*) FROM parametric_risk_factors WHERE parametric_run_id = NEW.parametric_run_id) <> 97
    OR (SELECT COUNT(*) FROM parametric_factor_covariance WHERE parametric_run_id = NEW.parametric_run_id) <> 4753
    OR (SELECT COUNT(*) FROM parametric_risk_group_coverage WHERE parametric_run_id = NEW.parametric_run_id AND coverage_status <> 'BLOCKED') <> 18
    OR EXISTS (SELECT 1 FROM parametric_risk_group_coverage WHERE parametric_run_id = NEW.parametric_run_id AND coverage_status = 'BLOCKED')
    OR (SELECT COUNT(*) FROM parametric_group_sensitivities WHERE parametric_run_id = NEW.parametric_run_id) <> 1746
    OR (SELECT COUNT(*) FROM parametric_var_es WHERE parametric_run_id = NEW.parametric_run_id) <> 72
    OR (SELECT COUNT(*) FROM parametric_interaction_scenarios WHERE parametric_run_id = NEW.parametric_run_id) <> 14076
    OR (SELECT COUNT(*) FROM parametric_interaction_summary WHERE parametric_run_id = NEW.parametric_run_id) <> 18
    OR (SELECT COUNT(*) FROM parametric_risk_control_results WHERE parametric_run_id = NEW.parametric_run_id AND status = 'PASS') <> 12
    OR EXISTS (SELECT 1 FROM parametric_risk_control_results WHERE parametric_run_id = NEW.parametric_run_id AND status = 'FAIL')
)
BEGIN
    SELECT RAISE(ABORT, 'Parametric success requires complete reconciled outputs and controls');
END;

CREATE VIEW IF NOT EXISTS parametric_var_es_reporting AS
SELECT result.*
FROM parametric_var_es AS result
JOIN parametric_risk_run_summary AS summary USING (parametric_run_id)
WHERE summary.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS parametric_risk_run_reconciliation AS
WITH counts AS (
SELECT s.parametric_run_id, s.run_status, s.coverage_status,
    (SELECT COUNT(*) FROM parametric_risk_inputs i WHERE i.parametric_run_id = s.parametric_run_id) AS input_count,
    (SELECT COUNT(*) FROM parametric_risk_factors f WHERE f.parametric_run_id = s.parametric_run_id) AS factor_count,
    (SELECT COUNT(*) FROM parametric_factor_covariance c WHERE c.parametric_run_id = s.parametric_run_id) AS covariance_count,
    (SELECT COUNT(*) FROM parametric_risk_group_coverage g WHERE g.parametric_run_id = s.parametric_run_id) AS group_count,
    (SELECT COUNT(*) FROM parametric_group_sensitivities x WHERE x.parametric_run_id = s.parametric_run_id) AS sensitivity_count,
    (SELECT COUNT(*) FROM parametric_var_es r WHERE r.parametric_run_id = s.parametric_run_id) AS result_count,
    (SELECT COUNT(*) FROM parametric_interaction_scenarios d WHERE d.parametric_run_id = s.parametric_run_id) AS diagnostic_count,
    (SELECT COUNT(*) FROM parametric_interaction_summary d WHERE d.parametric_run_id = s.parametric_run_id) AS diagnostic_summary_count,
    (SELECT COUNT(*) FROM parametric_risk_control_results c WHERE c.parametric_run_id = s.parametric_run_id) AS control_count,
    (SELECT COUNT(*) FROM parametric_risk_control_results c WHERE c.parametric_run_id = s.parametric_run_id AND c.status = 'FAIL') AS failed_control_count,
    s.blocking_control_count, s.is_reconciled AS summary_is_reconciled,
    s.scenario_count AS summary_scenario_count,
    s.aggregation_group_count AS summary_group_count,
    s.result_count AS summary_result_count
FROM parametric_risk_run_summary s
)
SELECT counts.*,
    CASE
        WHEN run_status = 'SUCCESS' AND input_count = 26 AND factor_count = 97
            AND covariance_count = 4753 AND group_count = 18 AND sensitivity_count = 1746
            AND result_count = 72 AND diagnostic_count = 14076 AND diagnostic_summary_count = 18
            AND control_count = 12 AND failed_control_count = 0 AND blocking_control_count = 0
            AND summary_scenario_count = 782 AND summary_group_count = group_count
            AND summary_result_count = result_count
            AND summary_is_reconciled = 1 THEN 1
        WHEN run_status = 'FAILED' AND result_count = 0 AND diagnostic_count = 0
            AND diagnostic_summary_count = 0 AND control_count = 12
            AND failed_control_count = blocking_control_count AND blocking_control_count > 0
            AND summary_scenario_count = 0 AND summary_group_count = 0 AND summary_result_count = 0
            AND summary_is_reconciled = 0 THEN 1
        ELSE 0
    END AS is_reconciled
FROM counts;
