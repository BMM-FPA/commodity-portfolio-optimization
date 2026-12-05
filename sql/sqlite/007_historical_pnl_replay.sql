PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS pnl_run_summary (
    run_id TEXT PRIMARY KEY,
    coverage_status TEXT NOT NULL CHECK (
        coverage_status IN ('FULL', 'PARTIAL', 'FAILED')
    ),
    policy_version TEXT NOT NULL CHECK (policy_version = 'stage5b-1.0'),
    completed_at TEXT NOT NULL,
    historical_start_date TEXT NOT NULL,
    historical_end_date TEXT NOT NULL,
    selected_contract_count INTEGER NOT NULL CHECK (selected_contract_count >= 0),
    valued_contract_count INTEGER NOT NULL CHECK (valued_contract_count >= 0),
    excluded_contract_count INTEGER NOT NULL CHECK (excluded_contract_count >= 0),
    unsupported_contract_count INTEGER NOT NULL
        CHECK (unsupported_contract_count >= 0),
    blocked_contract_count INTEGER NOT NULL CHECK (blocked_contract_count >= 0),
    scenario_count INTEGER NOT NULL CHECK (scenario_count >= 0),
    contract_result_count INTEGER NOT NULL CHECK (contract_result_count >= 0),
    aggregation_count INTEGER NOT NULL CHECK (aggregation_count >= 0),
    control_count INTEGER NOT NULL CHECK (control_count = 10),
    blocking_control_count INTEGER NOT NULL CHECK (blocking_control_count >= 0),
    reconciliation_tolerance REAL NOT NULL
        CHECK (reconciliation_tolerance > 0),
    is_reconciled INTEGER NOT NULL CHECK (is_reconciled IN (0, 1)),
    CHECK (
        selected_contract_count = valued_contract_count
            + excluded_contract_count
            + unsupported_contract_count
            + blocked_contract_count
    ),
    CHECK (
        (coverage_status = 'FULL'
            AND unsupported_contract_count = 0
            AND blocked_contract_count = 0
            AND blocking_control_count = 0
            AND is_reconciled = 1)
        OR (coverage_status = 'PARTIAL'
            AND unsupported_contract_count > 0
            AND blocked_contract_count = 0
            AND blocking_control_count = 0
            AND is_reconciled = 1)
        OR (coverage_status = 'FAILED'
            AND blocking_control_count > 0
            AND is_reconciled = 0)
    ),
    CHECK (historical_start_date <= historical_end_date),
    FOREIGN KEY (run_id) REFERENCES valuation_runs(run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS pnl_run_inputs (
    run_id TEXT NOT NULL,
    dataset_name TEXT NOT NULL CHECK (
        dataset_name IN (
            'VALUATION_CONTRACT_RESULTS',
            'VALUATION_DELIVERY_RESULTS',
            'STAGE5A_CONTRACT_EXPOSURES',
            'HISTORICAL_FORWARD_CURVES',
            'HISTORICAL_FX_RATES'
        )
    ),
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    source_version TEXT NOT NULL CHECK (length(trim(source_version)) > 0),
    seed_id INTEGER CHECK (seed_id IS NULL OR seed_id >= 0),
    record_count INTEGER NOT NULL CHECK (record_count >= 0),
    content_fingerprint TEXT NOT NULL
        CHECK (length(trim(content_fingerprint)) > 0),
    PRIMARY KEY (run_id, dataset_name),
    CHECK (start_date <= end_date),
    FOREIGN KEY (run_id) REFERENCES valuation_runs(run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS pnl_scenarios (
    run_id TEXT NOT NULL,
    scenario_index INTEGER NOT NULL CHECK (scenario_index > 0),
    previous_date TEXT NOT NULL,
    scenario_date TEXT NOT NULL,
    fx_return REAL NOT NULL,
    factor_returns_json TEXT NOT NULL
        CHECK (length(trim(factor_returns_json)) > 0),
    factor_return_count INTEGER NOT NULL CHECK (factor_return_count = 96),
    contract_result_count INTEGER NOT NULL CHECK (contract_result_count >= 0),
    aggregation_count INTEGER NOT NULL CHECK (aggregation_count >= 0),
    is_reconciled INTEGER NOT NULL CHECK (is_reconciled IN (0, 1)),
    PRIMARY KEY (run_id, scenario_index),
    CHECK (previous_date < scenario_date),
    FOREIGN KEY (run_id) REFERENCES valuation_runs(run_id) ON DELETE CASCADE,
    FOREIGN KEY (previous_date) REFERENCES calendar(calendar_date),
    FOREIGN KEY (scenario_date) REFERENCES calendar(calendar_date)
);

CREATE TABLE IF NOT EXISTS contract_pnl_results (
    run_id TEXT NOT NULL,
    scenario_index INTEGER NOT NULL,
    contract_id TEXT NOT NULL,
    outcome_status TEXT NOT NULL CHECK (
        outcome_status IN ('VALUED', 'EXCLUDED', 'UNSUPPORTED', 'BLOCKED')
    ),
    pnl_eur REAL,
    pnl_chf REAL,
    reason TEXT,
    PRIMARY KEY (run_id, scenario_index, contract_id),
    CHECK (
        (outcome_status = 'VALUED'
            AND pnl_eur IS NOT NULL
            AND pnl_chf IS NOT NULL
            AND reason IS NULL)
        OR (outcome_status IN ('EXCLUDED', 'UNSUPPORTED', 'BLOCKED')
            AND pnl_eur IS NULL
            AND pnl_chf IS NULL
            AND reason IS NOT NULL
            AND length(trim(reason)) > 0)
    ),
    FOREIGN KEY (run_id, scenario_index)
        REFERENCES pnl_scenarios(run_id, scenario_index) ON DELETE CASCADE,
    FOREIGN KEY (run_id, contract_id)
        REFERENCES contract_exposures(run_id, contract_id),
    FOREIGN KEY (run_id, contract_id)
        REFERENCES valuation_contract_results(run_id, contract_id)
);

CREATE TABLE IF NOT EXISTS pnl_aggregations (
    run_id TEXT NOT NULL,
    scenario_index INTEGER NOT NULL,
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
    commodity TEXT CHECK (commodity IN ('POWER', 'GAS')),
    contract_count INTEGER NOT NULL CHECK (contract_count > 0),
    valued_contract_count INTEGER NOT NULL CHECK (valued_contract_count >= 0),
    excluded_contract_count INTEGER NOT NULL CHECK (excluded_contract_count >= 0),
    unsupported_contract_count INTEGER NOT NULL
        CHECK (unsupported_contract_count >= 0),
    blocked_contract_count INTEGER NOT NULL CHECK (blocked_contract_count >= 0),
    pnl_eur REAL NOT NULL,
    pnl_chf REAL NOT NULL,
    PRIMARY KEY (run_id, scenario_index, aggregation_level, aggregation_key),
    CHECK (
        contract_count = valued_contract_count
            + excluded_contract_count
            + unsupported_contract_count
            + blocked_contract_count
    ),
    FOREIGN KEY (run_id, scenario_index)
        REFERENCES pnl_scenarios(run_id, scenario_index) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS pnl_control_results (
    run_id TEXT NOT NULL,
    control_name TEXT NOT NULL CHECK (
        control_name IN (
            'stage4_run_eligibility',
            'stage5a_exposure_eligibility',
            'run_identity_consistency',
            'historical_date_coverage',
            'fx_observation_integrity',
            'forward_curve_coverage',
            'base_curve_mapping',
            'market_data_numeric_validity',
            'contract_delivery_reconciliation',
            'pnl_aggregation_reconciliation'
        )
    ),
    dataset_name TEXT NOT NULL CHECK (length(trim(dataset_name)) > 0),
    severity TEXT NOT NULL CHECK (severity = 'BLOCKING'),
    expected_value TEXT NOT NULL,
    observed_value TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL', 'WARN')),
    exception_message TEXT,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (run_id, control_name),
    FOREIGN KEY (run_id) REFERENCES valuation_runs(run_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_pnl_scenarios_dates
    ON pnl_scenarios(run_id, scenario_date);
CREATE INDEX IF NOT EXISTS idx_contract_pnl_status
    ON contract_pnl_results(run_id, scenario_index, outcome_status);
CREATE INDEX IF NOT EXISTS idx_pnl_aggregations_level
    ON pnl_aggregations(run_id, scenario_index, aggregation_level);

CREATE TRIGGER IF NOT EXISTS trg_pnl_summary_control_evidence
BEFORE INSERT ON pnl_run_summary
WHEN (
        SELECT COUNT(*)
        FROM pnl_control_results
        WHERE run_id = NEW.run_id
    ) <> NEW.control_count
    OR (
        NEW.coverage_status = 'FAILED'
        AND NOT EXISTS (
            SELECT 1
            FROM pnl_control_results
            WHERE run_id = NEW.run_id
                AND severity = 'BLOCKING'
                AND status = 'FAIL'
        )
    )
    OR (
        NEW.coverage_status IN ('FULL', 'PARTIAL')
        AND EXISTS (
            SELECT 1
            FROM pnl_control_results
            WHERE run_id = NEW.run_id
                AND severity = 'BLOCKING'
                AND status = 'FAIL'
        )
    )
BEGIN
    SELECT RAISE(
        ABORT,
        'P&L coverage status must match blocking-control evidence'
    );
END;

CREATE VIEW IF NOT EXISTS pnl_run_reconciliation AS
WITH scenario_counts AS (
    SELECT run_id, COUNT(*) AS actual_scenario_count
    FROM pnl_scenarios
    GROUP BY run_id
),
contract_totals AS (
    SELECT
        run_id,
        COUNT(*) AS actual_contract_result_count,
        COUNT(DISTINCT scenario_index) AS result_scenario_count
    FROM contract_pnl_results
    GROUP BY run_id
),
aggregation_totals AS (
    SELECT run_id, COUNT(*) AS actual_aggregation_count
    FROM pnl_aggregations
    GROUP BY run_id
),
scenario_contract_counts AS (
    SELECT run_id, scenario_index, COUNT(*) AS contract_count
    FROM contract_pnl_results
    GROUP BY run_id, scenario_index
),
scenario_portfolio_aggregates AS (
    SELECT
        run_id,
        scenario_index,
        aggregation_key,
        pnl_eur,
        pnl_chf,
        contract_count
    FROM pnl_aggregations
    WHERE aggregation_level = 'PORTFOLIO'
),
scenario_contract_values AS (
    SELECT
        run_id,
        scenario_index,
        SUM(COALESCE(pnl_eur, 0)) AS pnl_eur,
        SUM(COALESCE(pnl_chf, 0)) AS pnl_chf,
        COUNT(*) AS contract_count
    FROM contract_pnl_results
    GROUP BY run_id, scenario_index
),
scenario_checks AS (
    SELECT
        scenarios.run_id,
        SUM(
            CASE
                WHEN COALESCE(scenario_contract_counts.contract_count, 0)
                        <> summary.selected_contract_count
                    OR scenario_portfolio_aggregates.aggregation_key IS NULL
                    OR ABS(scenario_portfolio_aggregates.pnl_eur
                        - COALESCE(scenario_contract_values.pnl_eur, 0))
                        > summary.reconciliation_tolerance
                    OR ABS(scenario_portfolio_aggregates.pnl_chf
                        - COALESCE(scenario_contract_values.pnl_chf, 0))
                        > summary.reconciliation_tolerance
                    OR scenario_portfolio_aggregates.contract_count
                        <> summary.selected_contract_count
                THEN 1 ELSE 0
            END
        ) AS invalid_scenario_count
    FROM pnl_scenarios AS scenarios
    JOIN pnl_run_summary AS summary USING (run_id)
    LEFT JOIN scenario_contract_counts
        ON scenario_contract_counts.run_id = scenarios.run_id
        AND scenario_contract_counts.scenario_index = scenarios.scenario_index
    LEFT JOIN scenario_portfolio_aggregates
        ON scenario_portfolio_aggregates.run_id = scenarios.run_id
        AND scenario_portfolio_aggregates.scenario_index = scenarios.scenario_index
    LEFT JOIN scenario_contract_values
        ON scenario_contract_values.run_id = scenarios.run_id
        AND scenario_contract_values.scenario_index = scenarios.scenario_index
    GROUP BY scenarios.run_id
),
control_counts AS (
    SELECT
        run_id,
        COUNT(*) AS actual_control_count,
        SUM(CASE WHEN status = 'FAIL' THEN 1 ELSE 0 END) AS failed_control_count
    FROM pnl_control_results
    GROUP BY run_id
)
SELECT
    summary.run_id,
    summary.coverage_status,
    summary.scenario_count,
    COALESCE(scenario_counts.actual_scenario_count, 0)
        AS actual_scenario_count,
    summary.contract_result_count,
    COALESCE(contract_totals.actual_contract_result_count, 0)
        AS actual_contract_result_count,
    summary.aggregation_count,
    COALESCE(aggregation_totals.actual_aggregation_count, 0)
        AS actual_aggregation_count,
    summary.control_count,
    COALESCE(control_counts.actual_control_count, 0) AS actual_control_count,
    COALESCE(control_counts.failed_control_count, 0) AS failed_control_count,
    COALESCE(scenario_checks.invalid_scenario_count, 0)
        AS invalid_scenario_count,
    CASE
        WHEN summary.scenario_count
                = COALESCE(scenario_counts.actual_scenario_count, 0)
            AND summary.contract_result_count
                = COALESCE(contract_totals.actual_contract_result_count, 0)
            AND summary.aggregation_count
                = COALESCE(aggregation_totals.actual_aggregation_count, 0)
            AND summary.control_count
                = COALESCE(control_counts.actual_control_count, 0)
            AND COALESCE(control_counts.failed_control_count, 0)
                = summary.blocking_control_count
            AND COALESCE(scenario_checks.invalid_scenario_count, 0) = 0
            AND summary.is_reconciled = 1
        THEN 1 ELSE 0
    END AS is_reconciled
FROM pnl_run_summary AS summary
LEFT JOIN scenario_counts USING (run_id)
LEFT JOIN contract_totals USING (run_id)
LEFT JOIN aggregation_totals USING (run_id)
LEFT JOIN scenario_checks USING (run_id)
LEFT JOIN control_counts USING (run_id);
