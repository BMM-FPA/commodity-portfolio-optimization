PRAGMA foreign_keys = ON;

BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS limit_monitoring_run_summary (
    limit_monitoring_run_id TEXT PRIMARY KEY CHECK (length(trim(limit_monitoring_run_id)) > 0),
    requested_lineage_json TEXT NOT NULL,
    stage5a_run_id TEXT REFERENCES exposure_run_summary(run_id),
    historical_risk_run_id TEXT REFERENCES historical_risk_run_summary(run_id),
    parametric_run_id TEXT REFERENCES parametric_risk_run_summary(parametric_run_id),
    volatility_run_id TEXT REFERENCES volatility_forecast_run_summary(volatility_run_id),
    monte_carlo_run_id TEXT REFERENCES monte_carlo_risk_run_summary(monte_carlo_run_id),
    stress_scenario_run_id TEXT REFERENCES stress_scenario_run_summary(stress_scenario_run_id),
    need_historical INTEGER CHECK (need_historical IN (0, 1)),
    need_parametric INTEGER CHECK (need_parametric IN (0, 1)),
    need_monte_carlo INTEGER CHECK (need_monte_carlo IN (0, 1)),
    need_stress INTEGER CHECK (need_stress IN (0, 1)),
    configuration_hash TEXT NOT NULL CHECK (length(configuration_hash) = 64),
    configuration_snapshot TEXT NOT NULL,
    manifest_hash TEXT CHECK (manifest_hash IS NULL OR length(manifest_hash) = 64),
    manifest_snapshot TEXT,
    catalogue_hash TEXT CHECK (catalogue_hash IS NULL OR length(catalogue_hash) = 64),
    catalogue_snapshot TEXT,
    execution_identity TEXT,
    monitoring_cutoff_utc TEXT NOT NULL,
    valuation_date TEXT,
    portfolio_id TEXT,
    is_retrospective INTEGER CHECK (is_retrospective IN (0, 1)),
    rerun_version INTEGER NOT NULL CHECK (rerun_version >= 0),
    rerun_reason TEXT,
    run_status TEXT NOT NULL CHECK (run_status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    started_at TEXT NOT NULL,
    completed_at TEXT,
    blocking_control_count INTEGER NOT NULL DEFAULT 0 CHECK (blocking_control_count >= 0),
    warning_control_count INTEGER NOT NULL DEFAULT 0 CHECK (warning_control_count >= 0),
    is_reconciled INTEGER NOT NULL DEFAULT 0 CHECK (is_reconciled IN (0, 1)),
    CHECK (rerun_version = 0 OR (rerun_reason IS NOT NULL AND length(trim(rerun_reason)) > 0)),
    CHECK (need_monte_carlo IS NULL OR need_monte_carlo = 0 OR need_parametric = 1),
    CHECK (need_stress IS NULL OR need_stress = 0 OR need_parametric = 1),
    CHECK (need_parametric IS NULL OR need_parametric = 0 OR need_historical = 1),
    CHECK (
        (run_status = 'RUNNING' AND completed_at IS NULL AND is_reconciled = 0)
        OR (run_status = 'FAILED' AND completed_at IS NOT NULL AND blocking_control_count > 0 AND is_reconciled = 0)
        OR (run_status = 'SUCCESS' AND completed_at IS NOT NULL AND blocking_control_count = 0
            AND is_reconciled = 1 AND stage5a_run_id IS NOT NULL
            AND valuation_date IS NOT NULL AND portfolio_id IS NOT NULL AND is_retrospective IS NOT NULL
            AND manifest_hash IS NOT NULL AND manifest_snapshot IS NOT NULL
            AND catalogue_hash IS NOT NULL AND catalogue_snapshot IS NOT NULL
            AND execution_identity IS NOT NULL
            AND need_historical IS NOT NULL AND need_parametric IS NOT NULL
            AND need_monte_carlo IS NOT NULL AND need_stress IS NOT NULL
            AND ((need_historical = 1 AND historical_risk_run_id IS NOT NULL)
                OR (need_historical = 0 AND historical_risk_run_id IS NULL))
            AND ((need_parametric = 1 AND parametric_run_id IS NOT NULL)
                OR (need_parametric = 0 AND parametric_run_id IS NULL))
            AND ((need_monte_carlo = 1 AND volatility_run_id IS NOT NULL AND monte_carlo_run_id IS NOT NULL)
                OR (need_monte_carlo = 0 AND volatility_run_id IS NULL AND monte_carlo_run_id IS NULL))
            AND ((need_stress = 1 AND stress_scenario_run_id IS NOT NULL)
                OR (need_stress = 0 AND stress_scenario_run_id IS NULL)))
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_limit_monitoring_execution
ON limit_monitoring_run_summary(execution_identity, rerun_version)
WHERE run_status IN ('RUNNING', 'SUCCESS') AND execution_identity IS NOT NULL;

CREATE TABLE IF NOT EXISTS limit_monitoring_inputs (
    limit_monitoring_run_id TEXT NOT NULL REFERENCES limit_monitoring_run_summary(limit_monitoring_run_id),
    dataset_name TEXT NOT NULL,
    source_run_id TEXT,
    selection_scope TEXT,
    record_count INTEGER,
    content_fingerprint TEXT,
    presence_status TEXT NOT NULL CHECK (presence_status IN ('PRESENT', 'MISSING', 'NOT_EVALUATED', 'NOT_REQUIRED')),
    status_reason TEXT,
    PRIMARY KEY (limit_monitoring_run_id, dataset_name),
    CHECK (
        (presence_status = 'PRESENT' AND record_count IS NOT NULL AND record_count >= 0
            AND content_fingerprint IS NOT NULL AND length(content_fingerprint) = 64
            AND status_reason IS NULL)
        OR (presence_status <> 'PRESENT' AND record_count IS NULL AND content_fingerprint IS NULL
            AND status_reason IS NOT NULL AND length(trim(status_reason)) > 0)
    )
);

CREATE TABLE IF NOT EXISTS limit_monitoring_obligations (
    limit_monitoring_run_id TEXT NOT NULL REFERENCES limit_monitoring_run_summary(limit_monitoring_run_id),
    obligation_id TEXT NOT NULL,
    selector_json TEXT NOT NULL,
    portfolio_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL CHECK (aggregation_level IN ('PORTFOLIO', 'BOOK', 'COMMODITY', 'MARKET', 'DIRECTION', 'CONTRACT_STATUS')),
    aggregation_key TEXT NOT NULL,
    metric TEXT NOT NULL CHECK (metric IN (
        'ABS_NET_MWH', 'GROSS_MWH', 'ABS_NET_MTM', 'GROSS_ABS_MTM', 'MTM_CONCENTRATION',
        'HISTORICAL_VAR', 'HISTORICAL_ES', 'PARAMETRIC_VAR', 'PARAMETRIC_ES',
        'MONTE_CARLO_VAR', 'MONTE_CARLO_ES', 'STRESS_LOSS'
    )),
    source_method TEXT NOT NULL,
    unit TEXT NOT NULL,
    currency TEXT,
    confidence_bps INTEGER,
    scenario_id TEXT,
    stress_catalog_version TEXT,
    stress_catalog_fingerprint TEXT,
    PRIMARY KEY (limit_monitoring_run_id, obligation_id),
    UNIQUE (limit_monitoring_run_id, selector_json),
    CHECK (
        (metric IN ('ABS_NET_MWH', 'GROSS_MWH') AND source_method = 'STAGE5A'
            AND unit = 'MWh' AND currency IS NULL)
        OR (metric IN ('ABS_NET_MTM', 'GROSS_ABS_MTM') AND source_method = 'STAGE5A'
            AND currency IS NOT NULL AND currency IN ('EUR', 'CHF') AND unit = currency)
        OR (metric = 'MTM_CONCENTRATION' AND source_method = 'STAGE5A' AND unit = 'FRACTION'
            AND currency IS NOT NULL AND currency IN ('EUR', 'CHF') AND aggregation_level <> 'PORTFOLIO')
        OR (metric IN ('HISTORICAL_VAR', 'HISTORICAL_ES') AND source_method = 'HISTORICAL'
            AND currency IS NOT NULL AND currency IN ('EUR', 'CHF') AND unit = currency)
        OR (metric IN ('PARAMETRIC_VAR', 'PARAMETRIC_ES') AND source_method = 'PARAMETRIC'
            AND currency IS NOT NULL AND currency IN ('EUR', 'CHF') AND unit = currency)
        OR (metric IN ('MONTE_CARLO_VAR', 'MONTE_CARLO_ES') AND source_method = 'MONTE_CARLO'
            AND currency IS NOT NULL AND currency IN ('EUR', 'CHF') AND unit = currency)
        OR (metric = 'STRESS_LOSS' AND source_method = 'STRESS'
            AND currency IS NOT NULL AND currency IN ('EUR', 'CHF') AND unit = currency)
    ),
    CHECK (
        (metric IN ('HISTORICAL_VAR', 'HISTORICAL_ES', 'PARAMETRIC_VAR', 'PARAMETRIC_ES',
                    'MONTE_CARLO_VAR', 'MONTE_CARLO_ES')
            AND confidence_bps IS NOT NULL AND confidence_bps IN (9500, 9900))
        OR (metric NOT IN ('HISTORICAL_VAR', 'HISTORICAL_ES', 'PARAMETRIC_VAR', 'PARAMETRIC_ES',
                           'MONTE_CARLO_VAR', 'MONTE_CARLO_ES') AND confidence_bps IS NULL)
    ),
    CHECK (
        (metric = 'STRESS_LOSS' AND scenario_id IS NOT NULL AND stress_catalog_version IS NOT NULL
            AND stress_catalog_fingerprint IS NOT NULL AND length(stress_catalog_fingerprint) = 64)
        OR (metric <> 'STRESS_LOSS' AND scenario_id IS NULL AND stress_catalog_version IS NULL
            AND stress_catalog_fingerprint IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS limit_monitoring_definitions (
    limit_monitoring_run_id TEXT NOT NULL,
    obligation_id TEXT NOT NULL,
    limit_id TEXT NOT NULL,
    definition_version INTEGER NOT NULL CHECK (definition_version > 0),
    definition_json TEXT NOT NULL,
    limit_amount TEXT NOT NULL,
    warning_fraction TEXT NOT NULL,
    critical_fraction TEXT NOT NULL,
    PRIMARY KEY (limit_monitoring_run_id, obligation_id),
    UNIQUE (limit_monitoring_run_id, limit_id, definition_version),
    FOREIGN KEY (limit_monitoring_run_id, obligation_id)
        REFERENCES limit_monitoring_obligations(limit_monitoring_run_id, obligation_id),
    CHECK (CAST(limit_amount AS REAL) > 0 AND CAST(limit_amount AS REAL) < 1.7976931348623157e308),
    CHECK (CAST(warning_fraction AS REAL) > 0 AND CAST(warning_fraction AS REAL) < 1),
    CHECK (CAST(critical_fraction AS REAL) > 1 AND CAST(critical_fraction AS REAL) < 1.7976931348623157e308)
);

CREATE TABLE IF NOT EXISTS limit_monitoring_group_coverage (
    limit_monitoring_run_id TEXT NOT NULL REFERENCES limit_monitoring_run_summary(limit_monitoring_run_id),
    metric_family TEXT NOT NULL CHECK (metric_family IN ('PHYSICAL_POSITION', 'VALUATION_EXPOSURE',
        'HISTORICAL_RISK', 'PARAMETRIC_RISK', 'MONTE_CARLO_RISK', 'STRESS_RESULT')),
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL CHECK (coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED',
        'UNSUPPORTED_ACTIVE', 'EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE', 'BLOCKED')),
    member_count INTEGER NOT NULL CHECK (member_count >= 0),
    applicable_count INTEGER NOT NULL CHECK (applicable_count >= 0),
    measured_count INTEGER NOT NULL CHECK (measured_count >= 0),
    unmeasured_count INTEGER NOT NULL CHECK (unmeasured_count >= 0),
    blocked_count INTEGER NOT NULL CHECK (blocked_count >= 0),
    excluded_count INTEGER NOT NULL CHECK (excluded_count >= 0),
    out_of_scope_valued_count INTEGER NOT NULL CHECK (out_of_scope_valued_count >= 0),
    source_coverage_json TEXT,
    PRIMARY KEY (limit_monitoring_run_id, metric_family, aggregation_level, aggregation_key),
    UNIQUE (limit_monitoring_run_id, metric_family, aggregation_level, aggregation_key, coverage_status),
    CHECK (member_count = applicable_count + excluded_count),
    CHECK (applicable_count = measured_count + unmeasured_count + blocked_count),
    CHECK (
        (coverage_status = 'FULLY_MEASURED' AND applicable_count > 0 AND measured_count = applicable_count
            AND unmeasured_count = 0 AND blocked_count = 0 AND out_of_scope_valued_count = 0)
        OR (coverage_status = 'PARTIALLY_MEASURED' AND measured_count > 0 AND unmeasured_count > 0
            AND blocked_count = 0 AND out_of_scope_valued_count = 0)
        OR (coverage_status = 'UNSUPPORTED_ACTIVE' AND measured_count = 0 AND unmeasured_count > 0
            AND blocked_count = 0 AND out_of_scope_valued_count = 0)
        OR (coverage_status = 'EXCLUDED_INACTIVE' AND member_count > 0 AND applicable_count = 0
            AND out_of_scope_valued_count = 0)
        OR (coverage_status = 'NO_ACTIVE_EXPOSURE' AND member_count = 0 AND applicable_count = 0
            AND out_of_scope_valued_count = 0)
        OR (coverage_status = 'BLOCKED' AND (blocked_count > 0 OR out_of_scope_valued_count > 0))
    )
);

CREATE TABLE IF NOT EXISTS limit_monitoring_results (
    limit_monitoring_run_id TEXT NOT NULL,
    obligation_id TEXT NOT NULL,
    metric_family TEXT NOT NULL,
    aggregation_level TEXT NOT NULL,
    aggregation_key TEXT NOT NULL,
    coverage_status TEXT NOT NULL,
    effective_coverage_status TEXT NOT NULL CHECK (effective_coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED',
        'UNSUPPORTED_ACTIVE', 'EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE', 'BLOCKED')),
    denominator_coverage_status TEXT CHECK (denominator_coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED',
        'UNSUPPORTED_ACTIVE', 'EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE', 'BLOCKED')),
    evaluation_status TEXT NOT NULL CHECK (evaluation_status IN ('EVALUATED', 'INDETERMINATE_PARTIAL',
        'INDETERMINATE_UNSUPPORTED', 'EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE', 'NOT_APPLICABLE', 'BLOCKED')),
    measure_value REAL,
    utilisation REAL,
    threshold_band TEXT CHECK (threshold_band IN ('BELOW_WARNING', 'WARNING', 'BREACH', 'CRITICAL')),
    subset_utilisation REAL,
    subset_band TEXT CHECK (subset_band IN ('BELOW_WARNING', 'WARNING', 'BREACH', 'CRITICAL')),
    source_value REAL,
    source_stressed_pnl REAL,
    source_stress_loss REAL,
    monitored_stress_loss REAL,
    evidence_json TEXT NOT NULL,
    PRIMARY KEY (limit_monitoring_run_id, obligation_id),
    FOREIGN KEY (limit_monitoring_run_id, obligation_id)
        REFERENCES limit_monitoring_definitions(limit_monitoring_run_id, obligation_id),
    FOREIGN KEY (limit_monitoring_run_id, metric_family, aggregation_level, aggregation_key, coverage_status)
        REFERENCES limit_monitoring_group_coverage(limit_monitoring_run_id, metric_family, aggregation_level, aggregation_key, coverage_status),
    CHECK (
        (denominator_coverage_status IS NULL AND effective_coverage_status = coverage_status)
        OR (denominator_coverage_status IS NOT NULL AND (
            ((coverage_status = 'BLOCKED' OR denominator_coverage_status = 'BLOCKED')
                AND effective_coverage_status = 'BLOCKED')
            OR (coverage_status <> 'BLOCKED' AND denominator_coverage_status <> 'BLOCKED'
                AND (coverage_status = 'UNSUPPORTED_ACTIVE' OR denominator_coverage_status = 'UNSUPPORTED_ACTIVE')
                AND effective_coverage_status = 'UNSUPPORTED_ACTIVE')
            OR (coverage_status NOT IN ('BLOCKED', 'UNSUPPORTED_ACTIVE')
                AND denominator_coverage_status NOT IN ('BLOCKED', 'UNSUPPORTED_ACTIVE')
                AND (coverage_status = 'PARTIALLY_MEASURED' OR denominator_coverage_status = 'PARTIALLY_MEASURED')
                AND effective_coverage_status = 'PARTIALLY_MEASURED')
            OR (coverage_status NOT IN ('BLOCKED', 'UNSUPPORTED_ACTIVE', 'PARTIALLY_MEASURED')
                AND denominator_coverage_status NOT IN ('BLOCKED', 'UNSUPPORTED_ACTIVE', 'PARTIALLY_MEASURED')
                AND effective_coverage_status = coverage_status)
        ))
    ),
    CHECK (
        (evaluation_status = 'EVALUATED' AND effective_coverage_status = 'FULLY_MEASURED'
            AND measure_value IS NOT NULL AND utilisation IS NOT NULL AND threshold_band IS NOT NULL
            AND subset_utilisation IS NULL AND subset_band IS NULL)
        OR (evaluation_status = 'INDETERMINATE_PARTIAL' AND effective_coverage_status = 'PARTIALLY_MEASURED'
            AND utilisation IS NULL AND threshold_band IS NULL
            AND ((measure_value IS NULL AND subset_utilisation IS NULL AND subset_band IS NULL)
                OR (measure_value IS NOT NULL AND subset_utilisation IS NOT NULL AND subset_band IS NOT NULL)))
        OR (evaluation_status = 'INDETERMINATE_UNSUPPORTED' AND effective_coverage_status = 'UNSUPPORTED_ACTIVE'
            AND measure_value IS NULL AND utilisation IS NULL AND threshold_band IS NULL
            AND subset_utilisation IS NULL AND subset_band IS NULL)
        OR (evaluation_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND effective_coverage_status = evaluation_status AND measure_value IS NOT NULL AND measure_value = 0
            AND utilisation IS NOT NULL AND utilisation = 0 AND threshold_band IS NULL
            AND subset_utilisation IS NULL AND subset_band IS NULL)
        OR (evaluation_status = 'NOT_APPLICABLE' AND measure_value IS NULL AND utilisation IS NULL
            AND threshold_band IS NULL AND subset_utilisation IS NULL AND subset_band IS NULL)
        OR (evaluation_status = 'BLOCKED' AND effective_coverage_status = 'BLOCKED' AND measure_value IS NULL
            AND utilisation IS NULL AND threshold_band IS NULL AND subset_utilisation IS NULL AND subset_band IS NULL)
    ),
    CHECK (measure_value IS NULL OR (measure_value >= 0 AND measure_value < 1.7976931348623157e308)),
    CHECK (utilisation IS NULL OR (utilisation >= 0 AND utilisation < 1.7976931348623157e308)),
    CHECK (subset_utilisation IS NULL OR (subset_utilisation >= 0 AND subset_utilisation < 1.7976931348623157e308)),
    CHECK (
        (metric_family = 'STRESS_RESULT' AND
            ((evaluation_status = 'INDETERMINATE_UNSUPPORTED' AND source_stressed_pnl IS NULL
                AND source_stress_loss IS NULL AND monitored_stress_loss IS NULL)
            OR (source_stressed_pnl IS NOT NULL AND source_stress_loss IS NOT NULL
                AND monitored_stress_loss IS NOT NULL AND source_stress_loss = -source_stressed_pnl
                AND monitored_stress_loss = max(0, -source_stressed_pnl)
                AND measure_value IS NOT NULL AND measure_value = monitored_stress_loss)))
        OR (metric_family <> 'STRESS_RESULT' AND source_stressed_pnl IS NULL
            AND source_stress_loss IS NULL AND monitored_stress_loss IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS limit_monitoring_events (
    limit_monitoring_run_id TEXT NOT NULL,
    obligation_id TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('WARNING_OBSERVATION', 'BREACH_OBSERVATION',
        'CRITICAL_OBSERVATION', 'MEASURED_SUBSET_OBSERVATION')),
    observed_band TEXT NOT NULL CHECK (observed_band IN ('WARNING', 'BREACH', 'CRITICAL')),
    observed_at TEXT NOT NULL,
    PRIMARY KEY (limit_monitoring_run_id, obligation_id),
    FOREIGN KEY (limit_monitoring_run_id, obligation_id)
        REFERENCES limit_monitoring_results(limit_monitoring_run_id, obligation_id),
    CHECK (event_type = 'MEASURED_SUBSET_OBSERVATION' OR event_type = observed_band || '_OBSERVATION')
);

CREATE TABLE IF NOT EXISTS limit_monitoring_control_results (
    limit_monitoring_run_id TEXT NOT NULL REFERENCES limit_monitoring_run_summary(limit_monitoring_run_id),
    control_name TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('BLOCKING', 'WARNING')),
    status TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL', 'WARN', 'NOT_EVALUATED')),
    evidence TEXT NOT NULL,
    PRIMARY KEY (limit_monitoring_run_id, control_name),
    CHECK (severity = 'WARNING' OR status <> 'WARN')
);

CREATE TABLE IF NOT EXISTS limit_monitoring_definition_issues (
    limit_monitoring_run_id TEXT NOT NULL REFERENCES limit_monitoring_run_summary(limit_monitoring_run_id),
    issue_id INTEGER NOT NULL CHECK (issue_id > 0),
    obligation_id TEXT,
    limit_id TEXT,
    issue_code TEXT NOT NULL,
    evidence TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    PRIMARY KEY (limit_monitoring_run_id, issue_id)
);

CREATE TRIGGER IF NOT EXISTS limit_monitoring_run_initial_status
BEFORE INSERT ON limit_monitoring_run_summary WHEN NEW.run_status <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'limit monitoring runs must start in RUNNING state'); END;
CREATE TRIGGER IF NOT EXISTS limit_monitoring_run_immutable_update
BEFORE UPDATE ON limit_monitoring_run_summary WHEN OLD.run_status <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring run is immutable'); END;
CREATE TRIGGER IF NOT EXISTS limit_monitoring_run_immutable_delete
BEFORE DELETE ON limit_monitoring_run_summary WHEN OLD.run_status <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring run is immutable'); END;

CREATE TRIGGER IF NOT EXISTS limit_monitoring_success_integrity
BEFORE UPDATE OF run_status ON limit_monitoring_run_summary WHEN NEW.run_status = 'SUCCESS'
BEGIN
    SELECT CASE WHEN
        (SELECT COUNT(*) FROM limit_monitoring_inputs WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id) <> 65
        OR (SELECT COUNT(*) FROM limit_monitoring_control_results WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id) <> 15
        OR EXISTS (SELECT 1 FROM limit_monitoring_inputs WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id AND presence_status NOT IN ('PRESENT', 'NOT_REQUIRED'))
        OR EXISTS (SELECT 1 FROM limit_monitoring_control_results WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id AND severity = 'BLOCKING' AND status <> 'PASS')
        OR EXISTS (SELECT 1 FROM limit_monitoring_group_coverage WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id AND coverage_status = 'BLOCKED')
        OR EXISTS (SELECT 1 FROM limit_monitoring_results WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id AND evaluation_status = 'BLOCKED')
        OR EXISTS (SELECT 1 FROM limit_monitoring_definition_issues WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id)
        OR (SELECT COUNT(*) FROM limit_monitoring_obligations WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id) = 0
        OR (SELECT COUNT(*) FROM limit_monitoring_obligations WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id)
            <> (SELECT COUNT(*) FROM limit_monitoring_results WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id)
        OR (SELECT COUNT(*) FROM limit_monitoring_definitions WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id)
            <> (SELECT COUNT(*) FROM limit_monitoring_results WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id)
        OR EXISTS (
            SELECT 1 FROM limit_monitoring_results r
            WHERE r.limit_monitoring_run_id = NEW.limit_monitoring_run_id
              AND (r.threshold_band IN ('WARNING', 'BREACH', 'CRITICAL')
                   OR r.subset_band IN ('WARNING', 'BREACH', 'CRITICAL'))
              AND NOT EXISTS (SELECT 1 FROM limit_monitoring_events e
                  WHERE e.limit_monitoring_run_id = r.limit_monitoring_run_id AND e.obligation_id = r.obligation_id)
        )
        OR (NEW.need_historical = 1 AND NEW.historical_risk_run_id <> NEW.stage5a_run_id)
        OR (NEW.need_parametric = 1 AND NOT EXISTS (
            SELECT 1 FROM parametric_risk_run_summary p WHERE p.parametric_run_id = NEW.parametric_run_id
            AND p.valuation_run_id = NEW.stage5a_run_id AND p.exposure_run_id = NEW.stage5a_run_id
            AND p.replay_run_id = NEW.stage5a_run_id AND p.historical_risk_run_id = NEW.historical_risk_run_id
        ))
        OR (NEW.need_monte_carlo = 1 AND NOT EXISTS (
            SELECT 1 FROM monte_carlo_risk_run_summary m JOIN volatility_forecast_run_summary v
              ON m.volatility_run_id = v.volatility_run_id
            WHERE m.monte_carlo_run_id = NEW.monte_carlo_run_id AND m.volatility_run_id = NEW.volatility_run_id
              AND m.parametric_run_id = NEW.parametric_run_id AND v.parametric_run_id = NEW.parametric_run_id
        ))
        OR (NEW.need_stress = 1 AND NOT EXISTS (
            SELECT 1 FROM stress_scenario_run_summary g WHERE g.stress_scenario_run_id = NEW.stress_scenario_run_id
              AND g.parametric_run_id = NEW.parametric_run_id
        ))
        THEN RAISE(ABORT, 'limit monitoring successful output does not reconcile') END;
END;

CREATE TRIGGER IF NOT EXISTS limit_monitoring_failed_integrity
BEFORE UPDATE OF run_status ON limit_monitoring_run_summary WHEN NEW.run_status = 'FAILED'
BEGIN
    SELECT CASE WHEN
        (SELECT COUNT(*) FROM limit_monitoring_inputs WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id) <> 65
        OR (SELECT COUNT(*) FROM limit_monitoring_control_results WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id) <> 15
        OR NOT EXISTS (SELECT 1 FROM limit_monitoring_control_results WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id AND severity = 'BLOCKING' AND status = 'FAIL')
        OR EXISTS (SELECT 1 FROM limit_monitoring_obligations WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id)
        OR EXISTS (SELECT 1 FROM limit_monitoring_definitions WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id)
        OR EXISTS (SELECT 1 FROM limit_monitoring_group_coverage WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id)
        OR EXISTS (SELECT 1 FROM limit_monitoring_results WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id)
        OR EXISTS (SELECT 1 FROM limit_monitoring_events WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id)
        THEN RAISE(ABORT, 'limit monitoring failed output does not reconcile') END;
END;

CREATE TRIGGER IF NOT EXISTS limit_monitoring_event_coverage
BEFORE INSERT ON limit_monitoring_events
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM limit_monitoring_results r
        WHERE r.limit_monitoring_run_id = NEW.limit_monitoring_run_id AND r.obligation_id = NEW.obligation_id
        AND ((r.evaluation_status = 'EVALUATED' AND r.threshold_band = NEW.observed_band
              AND NEW.event_type = NEW.observed_band || '_OBSERVATION')
          OR (r.evaluation_status = 'INDETERMINATE_PARTIAL' AND r.subset_band = NEW.observed_band
              AND NEW.event_type = 'MEASURED_SUBSET_OBSERVATION'))
    ) THEN RAISE(ABORT, 'event does not match coverage and observed band') END;
END;

CREATE TRIGGER IF NOT EXISTS limit_monitoring_result_selector
BEFORE INSERT ON limit_monitoring_results
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM limit_monitoring_obligations o
        WHERE o.limit_monitoring_run_id = NEW.limit_monitoring_run_id AND o.obligation_id = NEW.obligation_id
          AND o.aggregation_level = NEW.aggregation_level AND o.aggregation_key = NEW.aggregation_key
          AND ((o.metric = 'MTM_CONCENTRATION' AND NEW.denominator_coverage_status IS NOT NULL)
              OR (o.metric <> 'MTM_CONCENTRATION' AND NEW.denominator_coverage_status IS NULL
                  AND NEW.evaluation_status <> 'NOT_APPLICABLE'))
          AND ((o.metric IN ('ABS_NET_MWH', 'GROSS_MWH') AND NEW.metric_family = 'PHYSICAL_POSITION')
              OR (o.metric IN ('ABS_NET_MTM', 'GROSS_ABS_MTM', 'MTM_CONCENTRATION') AND NEW.metric_family = 'VALUATION_EXPOSURE')
              OR (o.metric IN ('HISTORICAL_VAR', 'HISTORICAL_ES') AND NEW.metric_family = 'HISTORICAL_RISK')
              OR (o.metric IN ('PARAMETRIC_VAR', 'PARAMETRIC_ES') AND NEW.metric_family = 'PARAMETRIC_RISK')
              OR (o.metric IN ('MONTE_CARLO_VAR', 'MONTE_CARLO_ES') AND NEW.metric_family = 'MONTE_CARLO_RISK')
              OR (o.metric = 'STRESS_LOSS' AND NEW.metric_family = 'STRESS_RESULT'))
    ) THEN RAISE(ABORT, 'result does not match obligation selector') END;
END;

CREATE TRIGGER IF NOT EXISTS lmi_insert_guard BEFORE INSERT ON limit_monitoring_inputs
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring input is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lmi_update_guard BEFORE UPDATE ON limit_monitoring_inputs
WHEN OLD.limit_monitoring_run_id <> NEW.limit_monitoring_run_id OR
    (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring input is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lmi_delete_guard BEFORE DELETE ON limit_monitoring_inputs
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring input is immutable'); END;

CREATE TRIGGER IF NOT EXISTS lmo_insert_guard BEFORE INSERT ON limit_monitoring_obligations
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring obligation is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lmo_update_guard BEFORE UPDATE ON limit_monitoring_obligations
WHEN OLD.limit_monitoring_run_id <> NEW.limit_monitoring_run_id OR
    (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring obligation is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lmo_delete_guard BEFORE DELETE ON limit_monitoring_obligations
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring obligation is immutable'); END;

CREATE TRIGGER IF NOT EXISTS lmd_insert_guard BEFORE INSERT ON limit_monitoring_definitions
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring definition is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lmd_update_guard BEFORE UPDATE ON limit_monitoring_definitions
WHEN OLD.limit_monitoring_run_id <> NEW.limit_monitoring_run_id OR
    (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring definition is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lmd_delete_guard BEFORE DELETE ON limit_monitoring_definitions
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring definition is immutable'); END;

CREATE TRIGGER IF NOT EXISTS lmg_insert_guard BEFORE INSERT ON limit_monitoring_group_coverage
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring coverage is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lmg_update_guard BEFORE UPDATE ON limit_monitoring_group_coverage
WHEN OLD.limit_monitoring_run_id <> NEW.limit_monitoring_run_id OR
    (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring coverage is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lmg_delete_guard BEFORE DELETE ON limit_monitoring_group_coverage
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring coverage is immutable'); END;

CREATE TRIGGER IF NOT EXISTS lmr_insert_guard BEFORE INSERT ON limit_monitoring_results
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring result is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lmr_update_guard BEFORE UPDATE ON limit_monitoring_results
WHEN OLD.limit_monitoring_run_id <> NEW.limit_monitoring_run_id OR
    (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring result is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lmr_delete_guard BEFORE DELETE ON limit_monitoring_results
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring result is immutable'); END;

CREATE TRIGGER IF NOT EXISTS lme_insert_guard BEFORE INSERT ON limit_monitoring_events
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring event is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lme_update_guard BEFORE UPDATE ON limit_monitoring_events
WHEN OLD.limit_monitoring_run_id <> NEW.limit_monitoring_run_id OR
    (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring event is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lme_delete_guard BEFORE DELETE ON limit_monitoring_events
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring event is immutable'); END;

CREATE TRIGGER IF NOT EXISTS lmc_insert_guard BEFORE INSERT ON limit_monitoring_control_results
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring control is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lmc_update_guard BEFORE UPDATE ON limit_monitoring_control_results
WHEN OLD.limit_monitoring_run_id <> NEW.limit_monitoring_run_id OR
    (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring control is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lmc_delete_guard BEFORE DELETE ON limit_monitoring_control_results
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring control is immutable'); END;

CREATE TRIGGER IF NOT EXISTS lmx_insert_guard BEFORE INSERT ON limit_monitoring_definition_issues
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = NEW.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring issue is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lmx_update_guard BEFORE UPDATE ON limit_monitoring_definition_issues
WHEN OLD.limit_monitoring_run_id <> NEW.limit_monitoring_run_id OR
    (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring issue is immutable'); END;
CREATE TRIGGER IF NOT EXISTS lmx_delete_guard BEFORE DELETE ON limit_monitoring_definition_issues
WHEN (SELECT run_status FROM limit_monitoring_run_summary WHERE limit_monitoring_run_id = OLD.limit_monitoring_run_id) <> 'RUNNING'
BEGIN SELECT RAISE(ABORT, 'completed limit monitoring issue is immutable'); END;

CREATE VIEW IF NOT EXISTS limit_monitoring_reporting AS
SELECT r.*, o.selector_json, d.limit_id, d.definition_version, d.limit_amount,
       d.warning_fraction, d.critical_fraction, s.valuation_date, s.monitoring_cutoff_utc,
       s.is_retrospective, s.stage5a_run_id, s.historical_risk_run_id, s.parametric_run_id,
       s.volatility_run_id, s.monte_carlo_run_id, s.stress_scenario_run_id
FROM limit_monitoring_results r
JOIN limit_monitoring_obligations o USING (limit_monitoring_run_id, obligation_id)
JOIN limit_monitoring_definitions d USING (limit_monitoring_run_id, obligation_id)
JOIN limit_monitoring_run_summary s USING (limit_monitoring_run_id)
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS limit_monitoring_event_reporting AS
SELECT e.*, r.evaluation_status, r.coverage_status, r.measure_value, r.utilisation,
       r.subset_utilisation
FROM limit_monitoring_events e
JOIN limit_monitoring_reporting r USING (limit_monitoring_run_id, obligation_id);

CREATE VIEW IF NOT EXISTS limit_monitoring_definition_issue_reporting AS
SELECT i.*, s.run_status FROM limit_monitoring_definition_issues i
JOIN limit_monitoring_run_summary s USING (limit_monitoring_run_id);

CREATE VIEW IF NOT EXISTS limit_monitoring_coverage_reporting AS
SELECT c.*, s.valuation_date FROM limit_monitoring_group_coverage c
JOIN limit_monitoring_run_summary s USING (limit_monitoring_run_id)
WHERE s.run_status = 'SUCCESS';

CREATE VIEW IF NOT EXISTS limit_monitoring_run_reconciliation AS
WITH counts AS (
SELECT s.*,
    (SELECT COUNT(*) FROM limit_monitoring_inputs i WHERE i.limit_monitoring_run_id = s.limit_monitoring_run_id) AS input_count,
    (SELECT COUNT(*) FROM limit_monitoring_obligations o WHERE o.limit_monitoring_run_id = s.limit_monitoring_run_id) AS obligation_count,
    (SELECT COUNT(*) FROM limit_monitoring_definitions d WHERE d.limit_monitoring_run_id = s.limit_monitoring_run_id) AS definition_count,
    (SELECT COUNT(*) FROM limit_monitoring_group_coverage g WHERE g.limit_monitoring_run_id = s.limit_monitoring_run_id) AS coverage_count,
    (SELECT COUNT(*) FROM limit_monitoring_results r WHERE r.limit_monitoring_run_id = s.limit_monitoring_run_id) AS result_count,
    (SELECT COUNT(*) FROM limit_monitoring_events e WHERE e.limit_monitoring_run_id = s.limit_monitoring_run_id) AS event_count,
    (SELECT COUNT(*) FROM limit_monitoring_control_results c WHERE c.limit_monitoring_run_id = s.limit_monitoring_run_id) AS control_count,
    (SELECT COUNT(*) FROM limit_monitoring_definition_issues i WHERE i.limit_monitoring_run_id = s.limit_monitoring_run_id) AS issue_count,
    (SELECT COUNT(*) FROM limit_monitoring_control_results c WHERE c.limit_monitoring_run_id = s.limit_monitoring_run_id AND c.severity = 'BLOCKING' AND c.status = 'FAIL') AS failed_control_count
FROM limit_monitoring_run_summary s
)
SELECT counts.*,
    CASE WHEN input_count = 65 AND control_count = 15 AND
        ((run_status = 'SUCCESS' AND obligation_count > 0 AND obligation_count = definition_count
            AND definition_count = result_count AND issue_count = 0 AND failed_control_count = 0 AND is_reconciled = 1)
        OR (run_status = 'FAILED' AND obligation_count = 0 AND definition_count = 0 AND coverage_count = 0
            AND result_count = 0 AND event_count = 0 AND failed_control_count = blocking_control_count
            AND blocking_control_count > 0 AND is_reconciled = 0))
    THEN 1 ELSE 0 END AS counts_reconcile
FROM counts;

COMMIT;
