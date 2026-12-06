PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS historical_replay_pnl_attribution_run_summary (
    attribution_run_id TEXT PRIMARY KEY CHECK (length(trim(attribution_run_id)) > 0),
    requested_parametric_run_id TEXT NOT NULL CHECK (length(trim(requested_parametric_run_id)) > 0),
    parametric_run_id TEXT REFERENCES parametric_risk_run_summary(parametric_run_id),
    replay_run_id TEXT REFERENCES pnl_run_summary(run_id),
    historical_risk_run_id TEXT REFERENCES historical_risk_run_summary(run_id),
    valuation_run_id TEXT REFERENCES valuation_runs(run_id),
    exposure_run_id TEXT REFERENCES exposure_run_summary(run_id),
    configuration_version TEXT NOT NULL CHECK (configuration_version = 'stage5h-1.0'),
    configuration_hash TEXT NOT NULL CHECK (length(configuration_hash) = 64),
    configuration_snapshot TEXT NOT NULL,
    valuation_date TEXT NOT NULL,
    rerun_version INTEGER NOT NULL CHECK (rerun_version >= 0),
    rerun_reason TEXT,
    run_status TEXT NOT NULL CHECK (run_status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    coverage_status TEXT CHECK (coverage_status IN ('FULL', 'PARTIAL', 'FAILED')),
    started_at TEXT NOT NULL,
    completed_at TEXT,
    blocking_control_count INTEGER NOT NULL DEFAULT 0 CHECK (blocking_control_count >= 0),
    scenario_count INTEGER NOT NULL DEFAULT 0 CHECK (scenario_count >= 0),
    aggregation_group_count INTEGER NOT NULL DEFAULT 0 CHECK (aggregation_group_count >= 0),
    factor_contribution_count INTEGER NOT NULL DEFAULT 0 CHECK (factor_contribution_count >= 0),
    group_component_count INTEGER NOT NULL DEFAULT 0 CHECK (group_component_count >= 0),
    aggregation_reconciliation_count INTEGER NOT NULL DEFAULT 0
        CHECK (aggregation_reconciliation_count >= 0),
    is_reconciled INTEGER NOT NULL DEFAULT 0 CHECK (is_reconciled IN (0, 1)),
    CHECK (attribution_run_id <> requested_parametric_run_id),
    CHECK (parametric_run_id IS NULL OR attribution_run_id <> parametric_run_id),
    CHECK (replay_run_id IS NULL OR attribution_run_id <> replay_run_id),
    CHECK (historical_risk_run_id IS NULL OR attribution_run_id <> historical_risk_run_id),
    CHECK (valuation_run_id IS NULL OR attribution_run_id <> valuation_run_id),
    CHECK (exposure_run_id IS NULL OR attribution_run_id <> exposure_run_id),
    CHECK (parametric_run_id IS NULL OR parametric_run_id = requested_parametric_run_id),
    CHECK (rerun_version = 0 OR (rerun_reason IS NOT NULL AND length(trim(rerun_reason)) > 0)),
    CHECK (
        (run_status = 'RUNNING' AND coverage_status IS NULL AND completed_at IS NULL
            AND is_reconciled = 0 AND scenario_count = 0 AND aggregation_group_count = 0
            AND factor_contribution_count = 0 AND group_component_count = 0
            AND aggregation_reconciliation_count = 0)
        OR (run_status = 'FAILED' AND coverage_status = 'FAILED' AND completed_at IS NOT NULL
            AND blocking_control_count > 0 AND is_reconciled = 0
            AND scenario_count = 0 AND aggregation_group_count = 0
            AND factor_contribution_count = 0 AND group_component_count = 0
            AND aggregation_reconciliation_count = 0)
        OR (run_status = 'SUCCESS' AND coverage_status IN ('FULL', 'PARTIAL')
            AND completed_at IS NOT NULL AND blocking_control_count = 0 AND is_reconciled = 1
            AND parametric_run_id IS NOT NULL AND replay_run_id IS NOT NULL
            AND historical_risk_run_id IS NOT NULL AND valuation_run_id IS NOT NULL
            AND exposure_run_id IS NOT NULL AND scenario_count = 782
            AND aggregation_group_count = 18 AND factor_contribution_count = 1365372
            AND group_component_count = 14076 AND aggregation_reconciliation_count = 7820)
    ),
    UNIQUE (attribution_run_id, parametric_run_id, replay_run_id, historical_risk_run_id),
    UNIQUE (attribution_run_id, parametric_run_id),
    FOREIGN KEY (parametric_run_id, replay_run_id)
        REFERENCES parametric_risk_run_summary(parametric_run_id, replay_run_id),
    FOREIGN KEY (parametric_run_id, historical_risk_run_id)
        REFERENCES parametric_risk_run_summary(parametric_run_id, historical_risk_run_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_historical_replay_attribution_execution
ON historical_replay_pnl_attribution_run_summary (
    requested_parametric_run_id, configuration_hash, rerun_version
)
WHERE run_status IN ('RUNNING', 'SUCCESS');

CREATE TABLE IF NOT EXISTS historical_replay_pnl_attribution_inputs (
    attribution_run_id TEXT NOT NULL
        REFERENCES historical_replay_pnl_attribution_run_summary(attribution_run_id),
    dataset_name TEXT NOT NULL CHECK (dataset_name IN (
        'run_manifest', 'valuation_runs', 'valuation_run_summary', 'valuation_run_inputs',
        'validation_results', 'valuation_contract_results', 'valuation_delivery_results',
        'exposure_run_summary', 'contract_exposures', 'exposure_aggregations',
        'exposure_control_results', 'pnl_run_summary', 'pnl_run_inputs', 'pnl_scenarios',
        'contract_pnl_results', 'pnl_aggregations', 'pnl_control_results',
        'historical_risk_run_summary', 'historical_risk_inputs', 'historical_risk_group_coverage',
        'historical_risk_control_results', 'contracts', 'calendar', 'forward_curves',
        'fx_rates', 'markets', 'parametric_risk_run_summary', 'parametric_risk_inputs',
        'parametric_risk_factors', 'parametric_factor_covariance', 'parametric_risk_group_coverage',
        'parametric_group_sensitivities', 'parametric_var_es',
        'parametric_interaction_scenarios', 'parametric_interaction_summary',
        'parametric_risk_control_results'
    )),
    source_run_id TEXT,
    selection_scope TEXT NOT NULL CHECK (length(trim(selection_scope)) > 0),
    source_version TEXT NOT NULL CHECK (source_version = 'stage5h-input-v1'),
    record_count INTEGER,
    content_fingerprint TEXT,
    presence_status TEXT NOT NULL CHECK (presence_status IN ('PRESENT', 'MISSING', 'NOT_EVALUATED')),
    status_reason TEXT,
    PRIMARY KEY (attribution_run_id, dataset_name),
    CHECK (
        (presence_status = 'PRESENT' AND record_count IS NOT NULL AND record_count >= 0
            AND content_fingerprint IS NOT NULL AND length(content_fingerprint) = 64
            AND status_reason IS NULL)
        OR (presence_status IN ('MISSING', 'NOT_EVALUATED')
            AND record_count IS NULL AND content_fingerprint IS NULL
            AND status_reason IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS historical_replay_pnl_attribution_group_coverage (
    attribution_run_id TEXT NOT NULL
        REFERENCES historical_replay_pnl_attribution_run_summary(attribution_run_id),
    parametric_run_id TEXT NOT NULL,
    historical_risk_run_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL CHECK (aggregation_level IN (
        'PORTFOLIO', 'BOOK', 'COMMODITY', 'MARKET', 'DIRECTION', 'CONTRACT_STATUS'
    )),
    aggregation_key TEXT NOT NULL CHECK (length(trim(aggregation_key)) > 0),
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
    PRIMARY KEY (attribution_run_id, aggregation_level, aggregation_key),
    UNIQUE (attribution_run_id, aggregation_level, aggregation_key, coverage_status),
    FOREIGN KEY (attribution_run_id, parametric_run_id)
        REFERENCES historical_replay_pnl_attribution_run_summary(attribution_run_id, parametric_run_id),
    FOREIGN KEY (parametric_run_id, aggregation_level, aggregation_key, coverage_status)
        REFERENCES parametric_risk_group_coverage(
            parametric_run_id, aggregation_level, aggregation_key, coverage_status
        ),
    FOREIGN KEY (historical_risk_run_id, aggregation_level, aggregation_key)
        REFERENCES historical_risk_group_coverage(run_id, aggregation_level, aggregation_key),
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

CREATE TABLE IF NOT EXISTS historical_replay_pnl_attribution_factor_contributions (
    attribution_run_id TEXT NOT NULL,
    parametric_run_id TEXT NOT NULL,
    replay_run_id TEXT NOT NULL,
    scenario_index INTEGER NOT NULL CHECK (scenario_index BETWEEN 1 AND 782),
    scenario_date TEXT NOT NULL,
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL CHECK (coverage_status IN (
        'FULLY_MEASURED', 'PARTIALLY_MEASURED', 'UNSUPPORTED_ACTIVE',
        'EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE'
    )),
    factor_id TEXT NOT NULL,
    factor_ordinal INTEGER NOT NULL CHECK (factor_ordinal BETWEEN 1 AND 97),
    factor_type TEXT NOT NULL CHECK (factor_type IN ('COMMODITY', 'FX')),
    factor_return REAL,
    sensitivity_eur REAL,
    sensitivity_chf REAL,
    commodity_contribution_eur REAL,
    commodity_contribution_chf REAL,
    fx_contribution_eur REAL,
    fx_contribution_chf REAL,
    contribution_eur REAL,
    contribution_chf REAL,
    PRIMARY KEY (
        attribution_run_id, scenario_index, aggregation_level, aggregation_key, factor_id
    ),
    UNIQUE (
        attribution_run_id, scenario_index, aggregation_level, aggregation_key, factor_ordinal
    ),
    FOREIGN KEY (attribution_run_id, parametric_run_id)
        REFERENCES historical_replay_pnl_attribution_run_summary(attribution_run_id, parametric_run_id),
    FOREIGN KEY (replay_run_id, scenario_index)
        REFERENCES pnl_scenarios(run_id, scenario_index),
    FOREIGN KEY (attribution_run_id, aggregation_level, aggregation_key, coverage_status)
        REFERENCES historical_replay_pnl_attribution_group_coverage(
            attribution_run_id, aggregation_level, aggregation_key, coverage_status
        ),
    FOREIGN KEY (parametric_run_id, factor_id)
        REFERENCES parametric_risk_factors(parametric_run_id, factor_id),
    FOREIGN KEY (parametric_run_id, factor_ordinal)
        REFERENCES parametric_risk_factors(parametric_run_id, factor_ordinal),
    FOREIGN KEY (scenario_date) REFERENCES calendar(calendar_date),
    CHECK (
        (factor_ordinal = 97 AND factor_id = 'EUR_CHF' AND factor_type = 'FX')
        OR (factor_ordinal BETWEEN 1 AND 96 AND factor_type = 'COMMODITY'
            AND factor_id <> 'EUR_CHF')
    ),
    CHECK (
        (coverage_status = 'UNSUPPORTED_ACTIVE'
            AND factor_return IS NULL AND sensitivity_eur IS NULL AND sensitivity_chf IS NULL
            AND commodity_contribution_eur IS NULL AND commodity_contribution_chf IS NULL
            AND fx_contribution_eur IS NULL AND fx_contribution_chf IS NULL
            AND contribution_eur IS NULL AND contribution_chf IS NULL)
        OR (coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED')
            AND factor_return IS NOT NULL AND sensitivity_eur IS NOT NULL AND sensitivity_chf IS NOT NULL
            AND commodity_contribution_eur IS NOT NULL AND commodity_contribution_chf IS NOT NULL
            AND fx_contribution_eur IS NOT NULL AND fx_contribution_chf IS NOT NULL
            AND contribution_eur IS NOT NULL AND contribution_chf IS NOT NULL
            AND contribution_eur = commodity_contribution_eur + fx_contribution_eur
            AND contribution_chf = commodity_contribution_chf + fx_contribution_chf
            AND ((factor_type = 'COMMODITY' AND fx_contribution_eur = 0
                    AND fx_contribution_chf = 0)
                OR (factor_type = 'FX' AND commodity_contribution_eur = 0
                    AND commodity_contribution_chf = 0 AND contribution_eur = 0
                    AND fx_contribution_eur = 0)))
        OR (coverage_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND factor_return IS NOT NULL AND sensitivity_eur = 0 AND sensitivity_chf = 0
            AND commodity_contribution_eur = 0 AND commodity_contribution_chf = 0
            AND fx_contribution_eur = 0 AND fx_contribution_chf = 0
            AND contribution_eur = 0 AND contribution_chf = 0)
    ),
    CHECK (factor_return IS NULL OR (factor_return = factor_return
        AND abs(factor_return) < 1.7976931348623157e308)),
    CHECK (sensitivity_eur IS NULL OR (sensitivity_eur = sensitivity_eur
        AND abs(sensitivity_eur) < 1.7976931348623157e308)),
    CHECK (sensitivity_chf IS NULL OR (sensitivity_chf = sensitivity_chf
        AND abs(sensitivity_chf) < 1.7976931348623157e308)),
    CHECK (contribution_eur IS NULL OR (contribution_eur = contribution_eur
        AND abs(contribution_eur) < 1.7976931348623157e308)),
    CHECK (contribution_chf IS NULL OR (contribution_chf = contribution_chf
        AND abs(contribution_chf) < 1.7976931348623157e308))
);

CREATE TABLE IF NOT EXISTS historical_replay_pnl_attribution_group_components (
    attribution_run_id TEXT NOT NULL,
    replay_run_id TEXT NOT NULL,
    parametric_run_id TEXT NOT NULL,
    scenario_index INTEGER NOT NULL CHECK (scenario_index BETWEEN 1 AND 782),
    scenario_date TEXT NOT NULL,
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL CHECK (coverage_status IN (
        'FULLY_MEASURED', 'PARTIALLY_MEASURED', 'UNSUPPORTED_ACTIVE',
        'EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE'
    )),
    authoritative_pnl_eur REAL,
    authoritative_pnl_chf REAL,
    commodity_pnl_eur REAL,
    commodity_pnl_chf REAL,
    fx_pnl_eur REAL,
    fx_pnl_chf REAL,
    interaction_pnl_eur REAL,
    interaction_pnl_chf REAL,
    residual_pnl_eur REAL,
    residual_pnl_chf REAL,
    attributed_total_eur REAL,
    attributed_total_chf REAL,
    PRIMARY KEY (attribution_run_id, scenario_index, aggregation_level, aggregation_key),
    FOREIGN KEY (attribution_run_id, parametric_run_id)
        REFERENCES historical_replay_pnl_attribution_run_summary(attribution_run_id, parametric_run_id),
    FOREIGN KEY (replay_run_id, scenario_index, aggregation_level, aggregation_key)
        REFERENCES pnl_aggregations(run_id, scenario_index, aggregation_level, aggregation_key),
    FOREIGN KEY (replay_run_id, scenario_index)
        REFERENCES pnl_scenarios(run_id, scenario_index),
    FOREIGN KEY (attribution_run_id, aggregation_level, aggregation_key, coverage_status)
        REFERENCES historical_replay_pnl_attribution_group_coverage(
            attribution_run_id, aggregation_level, aggregation_key, coverage_status
        ),
    CHECK (
        (coverage_status = 'UNSUPPORTED_ACTIVE'
            AND authoritative_pnl_eur IS NULL AND authoritative_pnl_chf IS NULL
            AND commodity_pnl_eur IS NULL AND commodity_pnl_chf IS NULL
            AND fx_pnl_eur IS NULL AND fx_pnl_chf IS NULL
            AND interaction_pnl_eur IS NULL AND interaction_pnl_chf IS NULL
            AND residual_pnl_eur IS NULL AND residual_pnl_chf IS NULL
            AND attributed_total_eur IS NULL AND attributed_total_chf IS NULL)
        OR (coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED')
            AND authoritative_pnl_eur IS NOT NULL AND authoritative_pnl_chf IS NOT NULL
            AND commodity_pnl_eur IS NOT NULL AND commodity_pnl_chf IS NOT NULL
            AND fx_pnl_eur = 0 AND fx_pnl_chf IS NOT NULL
            AND interaction_pnl_eur = 0 AND interaction_pnl_chf IS NOT NULL
            AND residual_pnl_eur IS NOT NULL AND residual_pnl_chf IS NOT NULL
            AND attributed_total_eur IS NOT NULL AND attributed_total_chf IS NOT NULL
            AND attributed_total_eur = commodity_pnl_eur + fx_pnl_eur
                + interaction_pnl_eur + residual_pnl_eur
            AND attributed_total_chf = commodity_pnl_chf + fx_pnl_chf
                + interaction_pnl_chf + residual_pnl_chf)
        OR (coverage_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND authoritative_pnl_eur = 0 AND authoritative_pnl_chf = 0
            AND commodity_pnl_eur = 0 AND commodity_pnl_chf = 0
            AND fx_pnl_eur = 0 AND fx_pnl_chf = 0
            AND interaction_pnl_eur = 0 AND interaction_pnl_chf = 0
            AND residual_pnl_eur = 0 AND residual_pnl_chf = 0
            AND attributed_total_eur = 0 AND attributed_total_chf = 0)
    )
);

CREATE TABLE IF NOT EXISTS historical_replay_pnl_attribution_aggregation_reconciliation (
    attribution_run_id TEXT NOT NULL
        REFERENCES historical_replay_pnl_attribution_run_summary(attribution_run_id),
    replay_run_id TEXT NOT NULL,
    scenario_index INTEGER NOT NULL CHECK (scenario_index BETWEEN 1 AND 782),
    scenario_date TEXT NOT NULL,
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
    PRIMARY KEY (attribution_run_id, scenario_index, aggregation_level, currency),
    FOREIGN KEY (replay_run_id, scenario_index)
        REFERENCES pnl_scenarios(run_id, scenario_index),
    FOREIGN KEY (scenario_date) REFERENCES calendar(calendar_date),
    CHECK (
        (reconciliation_status = 'PASS' AND included_child_count > 0
            AND parent_pnl IS NOT NULL AND child_pnl_sum IS NOT NULL
            AND absolute_residual IS NOT NULL AND absolute_residual >= 0
            AND tolerance IS NOT NULL AND tolerance > 0 AND absolute_residual <= tolerance)
        OR (reconciliation_status = 'NOT_APPLICABLE' AND included_child_count = 0
            AND parent_pnl IS NULL AND child_pnl_sum IS NULL
            AND absolute_residual IS NULL AND tolerance IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS historical_replay_pnl_attribution_residual_investigations (
    attribution_run_id TEXT NOT NULL,
    parametric_run_id TEXT NOT NULL,
    replay_run_id TEXT NOT NULL,
    historical_risk_run_id TEXT NOT NULL,
    scenario_index INTEGER NOT NULL CHECK (scenario_index BETWEEN 1 AND 782),
    scenario_date TEXT NOT NULL,
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (currency IN ('EUR', 'CHF')),
    authoritative_pnl REAL NOT NULL,
    commodity_pnl REAL NOT NULL,
    fx_pnl REAL NOT NULL,
    interaction_pnl REAL NOT NULL,
    residual_pnl REAL NOT NULL,
    tolerance REAL NOT NULL CHECK (tolerance > 0),
    evidence TEXT NOT NULL CHECK (length(trim(evidence)) > 0),
    PRIMARY KEY (
        attribution_run_id, scenario_index, aggregation_level, aggregation_key, currency
    ),
    FOREIGN KEY (attribution_run_id, parametric_run_id, replay_run_id, historical_risk_run_id)
        REFERENCES historical_replay_pnl_attribution_run_summary(
            attribution_run_id, parametric_run_id, replay_run_id, historical_risk_run_id
        ),
    FOREIGN KEY (replay_run_id, scenario_index)
        REFERENCES pnl_scenarios(run_id, scenario_index),
    FOREIGN KEY (parametric_run_id, aggregation_level, aggregation_key)
        REFERENCES parametric_risk_group_coverage(parametric_run_id, aggregation_level, aggregation_key),
    FOREIGN KEY (historical_risk_run_id, aggregation_level, aggregation_key)
        REFERENCES historical_risk_group_coverage(run_id, aggregation_level, aggregation_key),
    CHECK (abs(residual_pnl) > tolerance),
    CHECK (authoritative_pnl = authoritative_pnl AND abs(authoritative_pnl) < 1.7976931348623157e308),
    CHECK (commodity_pnl = commodity_pnl AND abs(commodity_pnl) < 1.7976931348623157e308),
    CHECK (fx_pnl = fx_pnl AND abs(fx_pnl) < 1.7976931348623157e308),
    CHECK (interaction_pnl = interaction_pnl AND abs(interaction_pnl) < 1.7976931348623157e308),
    CHECK (residual_pnl = residual_pnl AND abs(residual_pnl) < 1.7976931348623157e308)
);

CREATE TABLE IF NOT EXISTS historical_replay_pnl_attribution_control_results (
    attribution_run_id TEXT NOT NULL
        REFERENCES historical_replay_pnl_attribution_run_summary(attribution_run_id),
    control_name TEXT NOT NULL CHECK (control_name IN (
        'source_run_eligibility', 'source_coverage_reconciliation', 'input_provenance_integrity',
        'factor_identity_reconciliation', 'scenario_panel_integrity', 'sensitivity_reconciliation',
        'factor_contribution_reconciliation', 'fx_attribution_reconciliation',
        'interaction_reconciliation', 'residual_tolerance_and_investigation',
        'coverage_output_reconciliation', 'inactive_zero_reconciliation',
        'aggregation_reconciliation', 'output_reconciliation'
    )),
    severity TEXT NOT NULL CHECK (severity = 'BLOCKING'),
    status TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL')),
    expected_value TEXT NOT NULL,
    observed_value TEXT NOT NULL,
    exception_message TEXT,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (attribution_run_id, control_name),
    CHECK ((status = 'PASS' AND exception_message IS NULL)
        OR (status = 'FAIL' AND exception_message IS NOT NULL))
);

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_starts_running
BEFORE INSERT ON historical_replay_pnl_attribution_run_summary
WHEN NEW.run_status <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stage 5H runs must start in RUNNING state'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_terminal
BEFORE UPDATE ON historical_replay_pnl_attribution_run_summary
WHEN OLD.run_status IN ('SUCCESS', 'FAILED')
BEGIN SELECT RAISE(ABORT, 'Completed Stage 5H runs are immutable'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_success
BEFORE UPDATE OF run_status ON historical_replay_pnl_attribution_run_summary
WHEN NEW.run_status = 'SUCCESS' AND (
    (SELECT COUNT(*) FROM historical_replay_pnl_attribution_inputs
     WHERE attribution_run_id = NEW.attribution_run_id
       AND presence_status = 'PRESENT') <> 36
    OR (SELECT COUNT(*) FROM historical_replay_pnl_attribution_inputs
        WHERE attribution_run_id = NEW.attribution_run_id) <> 36
    OR (SELECT COUNT(*) FROM historical_replay_pnl_attribution_group_coverage
        WHERE attribution_run_id = NEW.attribution_run_id) <> 18
    OR (SELECT COUNT(*) FROM historical_replay_pnl_attribution_factor_contributions
        WHERE attribution_run_id = NEW.attribution_run_id) <> 1365372
    OR (SELECT COUNT(*) FROM historical_replay_pnl_attribution_group_components
        WHERE attribution_run_id = NEW.attribution_run_id) <> 14076
    OR (SELECT COUNT(*) FROM historical_replay_pnl_attribution_aggregation_reconciliation
        WHERE attribution_run_id = NEW.attribution_run_id) <> 7820
    OR (SELECT COUNT(*) FROM historical_replay_pnl_attribution_control_results
        WHERE attribution_run_id = NEW.attribution_run_id
          AND severity = 'BLOCKING' AND status = 'PASS') <> 14
    OR EXISTS (SELECT 1 FROM historical_replay_pnl_attribution_group_coverage
        WHERE attribution_run_id = NEW.attribution_run_id AND coverage_status = 'BLOCKED')
    OR EXISTS (SELECT 1 FROM historical_replay_pnl_attribution_control_results
        WHERE attribution_run_id = NEW.attribution_run_id AND status <> 'PASS')
    OR EXISTS (SELECT 1 FROM historical_replay_pnl_attribution_residual_investigations
        WHERE attribution_run_id = NEW.attribution_run_id)
)
BEGIN SELECT RAISE(ABORT, 'Stage 5H success requires complete reconciled outputs'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_failed_no_outputs
BEFORE UPDATE OF run_status ON historical_replay_pnl_attribution_run_summary
WHEN NEW.run_status = 'FAILED' AND (
    EXISTS (SELECT 1 FROM historical_replay_pnl_attribution_group_coverage
        WHERE attribution_run_id = NEW.attribution_run_id)
    OR EXISTS (SELECT 1 FROM historical_replay_pnl_attribution_factor_contributions
        WHERE attribution_run_id = NEW.attribution_run_id)
    OR EXISTS (SELECT 1 FROM historical_replay_pnl_attribution_group_components
        WHERE attribution_run_id = NEW.attribution_run_id)
    OR EXISTS (SELECT 1 FROM historical_replay_pnl_attribution_aggregation_reconciliation
        WHERE attribution_run_id = NEW.attribution_run_id)
)
BEGIN SELECT RAISE(ABORT, 'Failed Stage 5H runs cannot retain calculation outputs'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_success_lineage
BEFORE UPDATE OF run_status ON historical_replay_pnl_attribution_run_summary
WHEN NEW.run_status = 'SUCCESS' AND NOT EXISTS (
    SELECT 1 FROM parametric_risk_run_summary p
    JOIN pnl_run_summary b ON b.run_id = NEW.replay_run_id
    JOIN historical_risk_run_summary c ON c.run_id = NEW.historical_risk_run_id
    WHERE p.parametric_run_id = NEW.parametric_run_id
      AND p.replay_run_id = NEW.replay_run_id
      AND p.historical_risk_run_id = NEW.historical_risk_run_id
      AND p.valuation_run_id = NEW.valuation_run_id
      AND p.exposure_run_id = NEW.exposure_run_id
      AND p.run_status = 'SUCCESS' AND p.is_reconciled = 1
      AND b.coverage_status IN ('FULL', 'PARTIAL') AND b.is_reconciled = 1
      AND c.coverage_status IN ('FULL', 'PARTIAL') AND c.is_reconciled = 1
)
BEGIN SELECT RAISE(ABORT, 'Stage 5H successful lineage does not reconcile'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_outputs_running
BEFORE INSERT ON historical_replay_pnl_attribution_group_coverage
WHEN (SELECT run_status FROM historical_replay_pnl_attribution_run_summary
      WHERE attribution_run_id = NEW.attribution_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stage 5H outputs require a running run'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_inputs_running
BEFORE INSERT ON historical_replay_pnl_attribution_inputs
WHEN (SELECT run_status FROM historical_replay_pnl_attribution_run_summary
      WHERE attribution_run_id = NEW.attribution_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stage 5H provenance requires a running run'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_contributions_running
BEFORE INSERT ON historical_replay_pnl_attribution_factor_contributions
WHEN (SELECT run_status FROM historical_replay_pnl_attribution_run_summary
      WHERE attribution_run_id = NEW.attribution_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stage 5H contributions require a running run'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_components_running
BEFORE INSERT ON historical_replay_pnl_attribution_group_components
WHEN (SELECT run_status FROM historical_replay_pnl_attribution_run_summary
      WHERE attribution_run_id = NEW.attribution_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stage 5H components require a running run'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_aggregation_running
BEFORE INSERT ON historical_replay_pnl_attribution_aggregation_reconciliation
WHEN (SELECT run_status FROM historical_replay_pnl_attribution_run_summary
      WHERE attribution_run_id = NEW.attribution_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stage 5H aggregation requires a running run'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_investigations_running
BEFORE INSERT ON historical_replay_pnl_attribution_residual_investigations
WHEN (SELECT run_status FROM historical_replay_pnl_attribution_run_summary
      WHERE attribution_run_id = NEW.attribution_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stage 5H investigation evidence requires a running run'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_controls_running
BEFORE INSERT ON historical_replay_pnl_attribution_control_results
WHEN (SELECT run_status FROM historical_replay_pnl_attribution_run_summary
      WHERE attribution_run_id = NEW.attribution_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Stage 5H controls require a running run'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_coverage_source
BEFORE INSERT ON historical_replay_pnl_attribution_group_coverage
WHEN NOT EXISTS (
    SELECT 1
    FROM parametric_risk_group_coverage p
    JOIN historical_risk_group_coverage c
      ON c.run_id = NEW.historical_risk_run_id
     AND c.aggregation_level = NEW.aggregation_level
     AND c.aggregation_key = NEW.aggregation_key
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
      AND c.coverage_status = NEW.coverage_status
      AND c.coverage_policy_version = NEW.coverage_policy_version
      AND c.member_contract_count = NEW.member_contract_count
      AND c.active_risk_bearing_count = NEW.active_risk_bearing_count
      AND c.valued_active_count = NEW.valued_active_count
      AND c.unsupported_active_count = NEW.unsupported_active_count
      AND c.blocked_active_count = NEW.blocked_active_count
      AND c.excluded_inactive_count = NEW.excluded_inactive_count
      AND c.out_of_scope_valued_count = NEW.out_of_scope_valued_count
)
BEGIN SELECT RAISE(ABORT, 'Stage 5H coverage differs from Stage 5C.1/5D'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_factor_identity
BEFORE INSERT ON historical_replay_pnl_attribution_factor_contributions
WHEN NOT EXISTS (
    SELECT 1 FROM parametric_risk_factors f
    WHERE f.parametric_run_id = NEW.parametric_run_id
      AND f.factor_id = NEW.factor_id
      AND f.factor_ordinal = NEW.factor_ordinal
      AND f.factor_type = NEW.factor_type
)
BEGIN SELECT RAISE(ABORT, 'Stage 5H factor ID, ordinal and type do not match'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_inputs_no_update
BEFORE UPDATE ON historical_replay_pnl_attribution_inputs
BEGIN SELECT RAISE(ABORT, 'Stage 5H provenance is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_coverage_no_update
BEFORE UPDATE ON historical_replay_pnl_attribution_group_coverage
BEGIN SELECT RAISE(ABORT, 'Stage 5H coverage is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_contributions_no_update
BEFORE UPDATE ON historical_replay_pnl_attribution_factor_contributions
BEGIN SELECT RAISE(ABORT, 'Stage 5H contributions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_components_no_update
BEFORE UPDATE ON historical_replay_pnl_attribution_group_components
BEGIN SELECT RAISE(ABORT, 'Stage 5H components are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_aggregation_no_update
BEFORE UPDATE ON historical_replay_pnl_attribution_aggregation_reconciliation
BEGIN SELECT RAISE(ABORT, 'Stage 5H reconciliations are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_investigations_no_update
BEFORE UPDATE ON historical_replay_pnl_attribution_residual_investigations
BEGIN SELECT RAISE(ABORT, 'Stage 5H investigation evidence is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_controls_no_update
BEFORE UPDATE ON historical_replay_pnl_attribution_control_results
BEGIN SELECT RAISE(ABORT, 'Stage 5H controls are immutable'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_summary_no_delete
BEFORE DELETE ON historical_replay_pnl_attribution_run_summary
BEGIN SELECT RAISE(ABORT, 'Stage 5H run identity is immutable'); END;

CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_inputs_no_delete
BEFORE DELETE ON historical_replay_pnl_attribution_inputs
WHEN (SELECT run_status FROM historical_replay_pnl_attribution_run_summary
      WHERE attribution_run_id = OLD.attribution_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed Stage 5H provenance is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_coverage_no_delete
BEFORE DELETE ON historical_replay_pnl_attribution_group_coverage
WHEN (SELECT run_status FROM historical_replay_pnl_attribution_run_summary
      WHERE attribution_run_id = OLD.attribution_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed Stage 5H coverage is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_contributions_no_delete
BEFORE DELETE ON historical_replay_pnl_attribution_factor_contributions
WHEN (SELECT run_status FROM historical_replay_pnl_attribution_run_summary
      WHERE attribution_run_id = OLD.attribution_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed Stage 5H contributions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_components_no_delete
BEFORE DELETE ON historical_replay_pnl_attribution_group_components
WHEN (SELECT run_status FROM historical_replay_pnl_attribution_run_summary
      WHERE attribution_run_id = OLD.attribution_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed Stage 5H components are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_aggregation_no_delete
BEFORE DELETE ON historical_replay_pnl_attribution_aggregation_reconciliation
WHEN (SELECT run_status FROM historical_replay_pnl_attribution_run_summary
      WHERE attribution_run_id = OLD.attribution_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed Stage 5H reconciliations are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_investigations_no_delete
BEFORE DELETE ON historical_replay_pnl_attribution_residual_investigations
WHEN (SELECT run_status FROM historical_replay_pnl_attribution_run_summary
      WHERE attribution_run_id = OLD.attribution_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed Stage 5H investigation evidence is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_historical_replay_attribution_controls_no_delete
BEFORE DELETE ON historical_replay_pnl_attribution_control_results
WHEN (SELECT run_status FROM historical_replay_pnl_attribution_run_summary
      WHERE attribution_run_id = OLD.attribution_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'Completed Stage 5H controls are immutable'); END;

CREATE VIEW IF NOT EXISTS historical_replay_pnl_attribution_reporting AS
SELECT c.*, s.parametric_run_id, s.replay_run_id, s.historical_risk_run_id,
       s.valuation_date, s.coverage_status AS run_coverage_status
FROM historical_replay_pnl_attribution_group_components c
JOIN historical_replay_pnl_attribution_run_summary s USING (attribution_run_id)
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS historical_replay_pnl_attribution_factor_reporting AS
SELECT f.*, p.market_id, p.curve_rank
FROM historical_replay_pnl_attribution_factor_contributions f
JOIN parametric_risk_factors p
  ON p.parametric_run_id = f.parametric_run_id
 AND p.factor_id = f.factor_id AND p.factor_ordinal = f.factor_ordinal
JOIN historical_replay_pnl_attribution_run_summary s USING (attribution_run_id)
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS historical_replay_pnl_attribution_coverage_reporting AS
SELECT c.*, s.valuation_date, s.replay_run_id, s.parametric_run_id
FROM historical_replay_pnl_attribution_group_coverage c
JOIN historical_replay_pnl_attribution_run_summary s USING (attribution_run_id)
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS historical_replay_pnl_attribution_aggregation_reporting AS
SELECT a.*, s.replay_run_id, s.valuation_date
FROM historical_replay_pnl_attribution_aggregation_reconciliation a
JOIN historical_replay_pnl_attribution_run_summary s USING (attribution_run_id)
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS historical_replay_pnl_attribution_residual_investigation_reporting AS
SELECT i.*, s.run_status, s.configuration_hash
FROM historical_replay_pnl_attribution_residual_investigations i
JOIN historical_replay_pnl_attribution_run_summary s USING (attribution_run_id);

CREATE VIEW IF NOT EXISTS historical_replay_pnl_attribution_run_reconciliation AS
WITH counts AS (
    SELECT s.*,
        (SELECT COUNT(*) FROM historical_replay_pnl_attribution_inputs i
         WHERE i.attribution_run_id = s.attribution_run_id) AS input_count,
        (SELECT COUNT(*) FROM historical_replay_pnl_attribution_group_coverage g
         WHERE g.attribution_run_id = s.attribution_run_id) AS coverage_count,
        (SELECT COUNT(*) FROM historical_replay_pnl_attribution_factor_contributions f
         WHERE f.attribution_run_id = s.attribution_run_id) AS factor_contribution_count,
        (SELECT COUNT(*) FROM historical_replay_pnl_attribution_group_components c
         WHERE c.attribution_run_id = s.attribution_run_id) AS group_component_count,
        (SELECT COUNT(*) FROM historical_replay_pnl_attribution_aggregation_reconciliation a
         WHERE a.attribution_run_id = s.attribution_run_id) AS aggregation_reconciliation_count,
        (SELECT COUNT(*) FROM historical_replay_pnl_attribution_residual_investigations i
         WHERE i.attribution_run_id = s.attribution_run_id) AS investigation_count,
        (SELECT COUNT(*) FROM historical_replay_pnl_attribution_control_results c
         WHERE c.attribution_run_id = s.attribution_run_id) AS control_count,
        (SELECT COUNT(*) FROM historical_replay_pnl_attribution_control_results c
         WHERE c.attribution_run_id = s.attribution_run_id AND c.status = 'FAIL') AS failed_control_count
    FROM historical_replay_pnl_attribution_run_summary s
)
SELECT counts.*,
    CASE
        WHEN run_status = 'SUCCESS'
            AND input_count = 36 AND coverage_count = 18
            AND factor_contribution_count = 1365372 AND group_component_count = 14076
            AND aggregation_reconciliation_count = 7820 AND investigation_count = 0
            AND control_count = 14 AND failed_control_count = 0 AND is_reconciled = 1
        THEN 1
        WHEN run_status = 'FAILED'
            AND input_count = 36 AND coverage_count = 0
            AND factor_contribution_count = 0 AND group_component_count = 0
            AND aggregation_reconciliation_count = 0 AND control_count = 14
            AND failed_control_count = blocking_control_count
            AND blocking_control_count > 0 AND is_reconciled = 0
        THEN 1 ELSE 0
    END AS counts_reconcile
FROM counts;
