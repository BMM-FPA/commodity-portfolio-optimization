PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS historical_risk_run_summary (
    run_id TEXT PRIMARY KEY,
    coverage_status TEXT NOT NULL CHECK (
        coverage_status IN ('FULL', 'PARTIAL', 'FAILED')
    ),
    policy_version TEXT NOT NULL CHECK (policy_version = 'stage5c-1.0'),
    completed_at TEXT NOT NULL,
    historical_start_date TEXT NOT NULL,
    historical_end_date TEXT NOT NULL,
    scenario_count INTEGER NOT NULL CHECK (scenario_count >= 0),
    aggregation_group_count INTEGER NOT NULL CHECK (aggregation_group_count >= 0),
    result_count INTEGER NOT NULL CHECK (result_count >= 0),
    input_count INTEGER NOT NULL CHECK (input_count = 2),
    control_count INTEGER NOT NULL CHECK (control_count = 10),
    blocking_control_count INTEGER NOT NULL CHECK (blocking_control_count >= 0),
    reconciliation_tolerance REAL NOT NULL
        CHECK (reconciliation_tolerance > 0),
    is_reconciled INTEGER NOT NULL CHECK (is_reconciled IN (0, 1)),
    CHECK (historical_start_date <= historical_end_date),
    CHECK (
        (coverage_status IN ('FULL', 'PARTIAL')
            AND result_count = aggregation_group_count * 4
            AND blocking_control_count = 0
            AND is_reconciled = 1)
        OR (coverage_status = 'FAILED'
            AND result_count = 0
            AND blocking_control_count > 0
            AND is_reconciled = 0)
    ),
    FOREIGN KEY (run_id) REFERENCES pnl_run_summary(run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS historical_risk_inputs (
    run_id TEXT NOT NULL,
    dataset_name TEXT NOT NULL CHECK (
        dataset_name IN (
            'STAGE5B_RUN_SUMMARY',
            'STAGE5B_SCENARIO_AGGREGATIONS'
        )
    ),
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    source_version TEXT NOT NULL CHECK (length(trim(source_version)) > 0),
    record_count INTEGER NOT NULL CHECK (record_count >= 0),
    content_fingerprint TEXT NOT NULL
        CHECK (length(trim(content_fingerprint)) = 64),
    PRIMARY KEY (run_id, dataset_name),
    CHECK (start_date <= end_date),
    FOREIGN KEY (run_id) REFERENCES pnl_run_summary(run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS historical_var_es (
    run_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL CHECK (
        aggregation_level IN (
            'PORTFOLIO',
            'BOOK',
            'COMMODITY',
            'MARKET',
            'DIRECTION',
            'CONTRACT_STATUS'
        )
    ),
    aggregation_key TEXT NOT NULL CHECK (length(trim(aggregation_key)) > 0),
    currency TEXT NOT NULL CHECK (currency IN ('EUR', 'CHF')),
    confidence_level REAL NOT NULL CHECK (
        confidence_level IN (0.95, 0.99)
    ),
    observation_count INTEGER NOT NULL CHECK (observation_count > 0),
    tail_observation_mass REAL NOT NULL CHECK (tail_observation_mass > 0),
    value_at_risk_loss REAL NOT NULL,
    expected_shortfall_loss REAL NOT NULL,
    var_boundary_pnl REAL NOT NULL,
    es_tail_mean_pnl REAL NOT NULL,
    reconciliation_tolerance REAL NOT NULL
        CHECK (reconciliation_tolerance > 0),
    PRIMARY KEY (
        run_id,
        aggregation_level,
        aggregation_key,
        currency,
        confidence_level
    ),
    CHECK (
        ABS(var_boundary_pnl + value_at_risk_loss)
            <= reconciliation_tolerance
    ),
    CHECK (
        ABS(es_tail_mean_pnl + expected_shortfall_loss)
            <= reconciliation_tolerance
    ),
    CHECK (
        expected_shortfall_loss + reconciliation_tolerance
            >= value_at_risk_loss
    ),
    FOREIGN KEY (run_id)
        REFERENCES pnl_run_summary(run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS historical_risk_control_results (
    run_id TEXT NOT NULL,
    control_name TEXT NOT NULL CHECK (
        control_name IN (
            'stage5b_run_eligibility',
            'stage5b_coverage_eligibility',
            'stage5b_input_provenance',
            'scenario_sequence_completeness',
            'aggregation_group_completeness',
            'pnl_numeric_validity',
            'stage5b_reconciliation',
            'var_quantile_reconciliation',
            'es_tail_reconciliation',
            'risk_output_reconciliation'
        )
    ),
    dataset_name TEXT NOT NULL CHECK (length(trim(dataset_name)) > 0),
    severity TEXT NOT NULL CHECK (severity = 'BLOCKING'),
    expected_value TEXT NOT NULL,
    observed_value TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL')),
    exception_message TEXT,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (run_id, control_name),
    FOREIGN KEY (run_id)
        REFERENCES pnl_run_summary(run_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_historical_var_es_group
    ON historical_var_es(run_id, aggregation_level, aggregation_key);
CREATE INDEX IF NOT EXISTS idx_historical_risk_controls_status
    ON historical_risk_control_results(run_id, status);

CREATE TRIGGER IF NOT EXISTS trg_historical_risk_summary_controls
BEFORE INSERT ON historical_risk_run_summary
WHEN (
        SELECT COUNT(*)
        FROM historical_risk_control_results
        WHERE run_id = NEW.run_id
    ) <> NEW.control_count
    OR (
        NEW.coverage_status = 'FAILED'
        AND NOT EXISTS (
            SELECT 1
            FROM historical_risk_control_results
            WHERE run_id = NEW.run_id
                AND severity = 'BLOCKING'
                AND status = 'FAIL'
        )
    )
    OR (
        NEW.coverage_status IN ('FULL', 'PARTIAL')
        AND EXISTS (
            SELECT 1
            FROM historical_risk_control_results
            WHERE run_id = NEW.run_id
                AND severity = 'BLOCKING'
                AND status = 'FAIL'
        )
    )
BEGIN
    SELECT RAISE(
        ABORT,
        'Historical risk coverage must match blocking-control evidence'
    );
END;

CREATE VIEW IF NOT EXISTS historical_risk_run_reconciliation AS
WITH input_counts AS (
    SELECT run_id, COUNT(*) AS actual_input_count
    FROM historical_risk_inputs
    GROUP BY run_id
),
result_counts AS (
    SELECT
        run_id,
        COUNT(*) AS actual_result_count,
        COUNT(DISTINCT aggregation_level || ':' || aggregation_key)
            AS actual_group_count,
        MIN(observation_count) AS min_observation_count,
        MAX(observation_count) AS max_observation_count
    FROM historical_var_es
    GROUP BY run_id
),
control_counts AS (
    SELECT
        run_id,
        COUNT(*) AS actual_control_count,
        SUM(CASE WHEN status = 'FAIL' THEN 1 ELSE 0 END)
            AS failed_control_count
    FROM historical_risk_control_results
    GROUP BY run_id
)
SELECT
    summary.run_id,
    summary.coverage_status,
    summary.scenario_count,
    summary.aggregation_group_count,
    summary.result_count,
    COALESCE(result_counts.actual_result_count, 0) AS actual_result_count,
    COALESCE(result_counts.actual_group_count, 0) AS actual_group_count,
    summary.input_count,
    COALESCE(input_counts.actual_input_count, 0) AS actual_input_count,
    summary.control_count,
    COALESCE(control_counts.actual_control_count, 0) AS actual_control_count,
    COALESCE(control_counts.failed_control_count, 0) AS failed_control_count,
    CASE
        WHEN summary.result_count
                = COALESCE(result_counts.actual_result_count, 0)
            AND summary.aggregation_group_count
                = COALESCE(result_counts.actual_group_count, 0)
            AND summary.input_count
                = COALESCE(input_counts.actual_input_count, 0)
            AND summary.control_count
                = COALESCE(control_counts.actual_control_count, 0)
            AND summary.blocking_control_count
                = COALESCE(control_counts.failed_control_count, 0)
            AND (
                result_counts.min_observation_count IS NULL
                OR (
                    result_counts.min_observation_count = summary.scenario_count
                    AND result_counts.max_observation_count = summary.scenario_count
                )
            )
            AND (
                (summary.coverage_status = 'FAILED'
                    AND summary.is_reconciled = 0
                    AND COALESCE(result_counts.actual_result_count, 0) = 0)
                OR (summary.coverage_status IN ('FULL', 'PARTIAL')
                    AND summary.is_reconciled = 1
                    AND COALESCE(control_counts.failed_control_count, 0) = 0)
            )
        THEN 1 ELSE 0
    END AS is_reconciled
FROM historical_risk_run_summary AS summary
LEFT JOIN input_counts USING (run_id)
LEFT JOIN result_counts USING (run_id)
LEFT JOIN control_counts USING (run_id);
