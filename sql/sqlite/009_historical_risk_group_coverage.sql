PRAGMA foreign_keys = ON;

BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS historical_risk_group_coverage (
    run_id TEXT NOT NULL,
    aggregation_level TEXT NOT NULL CHECK (
        aggregation_level IN (
            'PORTFOLIO', 'BOOK', 'COMMODITY', 'MARKET', 'DIRECTION',
            'CONTRACT_STATUS'
        )
    ),
    aggregation_key TEXT NOT NULL CHECK (length(trim(aggregation_key)) > 0),
    coverage_status TEXT NOT NULL CHECK (
        coverage_status IN (
            'FULLY_MEASURED', 'PARTIALLY_MEASURED', 'UNSUPPORTED_ACTIVE',
            'EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE', 'BLOCKED'
        )
    ),
    coverage_policy_version TEXT NOT NULL
        CHECK (coverage_policy_version = 'stage5c-coverage-1.0'),
    member_contract_count INTEGER NOT NULL CHECK (member_contract_count >= 0),
    active_risk_bearing_count INTEGER NOT NULL
        CHECK (active_risk_bearing_count >= 0),
    valued_active_count INTEGER NOT NULL CHECK (valued_active_count >= 0),
    unsupported_active_count INTEGER NOT NULL
        CHECK (unsupported_active_count >= 0),
    blocked_active_count INTEGER NOT NULL CHECK (blocked_active_count >= 0),
    excluded_inactive_count INTEGER NOT NULL
        CHECK (excluded_inactive_count >= 0),
    out_of_scope_valued_count INTEGER NOT NULL
        CHECK (out_of_scope_valued_count >= 0),
    CHECK (
        member_contract_count = active_risk_bearing_count
            + excluded_inactive_count
    ),
    CHECK (
        active_risk_bearing_count = valued_active_count
            + unsupported_active_count + blocked_active_count
    ),
    CHECK (
        (coverage_status = 'FULLY_MEASURED'
            AND active_risk_bearing_count > 0
            AND valued_active_count = active_risk_bearing_count
            AND unsupported_active_count = 0
            AND blocked_active_count = 0
            AND out_of_scope_valued_count = 0)
        OR (coverage_status = 'PARTIALLY_MEASURED'
            AND valued_active_count > 0
            AND unsupported_active_count > 0
            AND blocked_active_count = 0
            AND out_of_scope_valued_count = 0)
        OR (coverage_status = 'UNSUPPORTED_ACTIVE'
            AND valued_active_count = 0
            AND unsupported_active_count > 0
            AND blocked_active_count = 0
            AND out_of_scope_valued_count = 0)
        OR (coverage_status = 'EXCLUDED_INACTIVE'
            AND active_risk_bearing_count = 0
            AND member_contract_count > 0
            AND out_of_scope_valued_count = 0)
        OR (coverage_status = 'NO_ACTIVE_EXPOSURE'
            AND member_contract_count = 0
            AND active_risk_bearing_count = 0
            AND out_of_scope_valued_count = 0)
        OR (coverage_status = 'BLOCKED'
            AND (blocked_active_count > 0 OR out_of_scope_valued_count > 0))
    ),
    PRIMARY KEY (run_id, aggregation_level, aggregation_key),
    FOREIGN KEY (run_id)
        REFERENCES historical_risk_run_summary(run_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_historical_risk_coverage_status
    ON historical_risk_group_coverage(run_id, coverage_status);

WITH exposure_groups AS (
    SELECT exposure.run_id, 'PORTFOLIO' AS aggregation_level,
           exposure.portfolio_id AS aggregation_key,
           exposure.outcome_status, exposure.contract_status,
           exposure.delivery_status, exposure.valuation_inclusion_flag,
           exposure.absolute_gross_mwh, contracts.risk_inclusion_flag
    FROM contract_exposures AS exposure JOIN contracts USING (contract_id)
    UNION ALL
    SELECT exposure.run_id, 'BOOK', exposure.book_id,
           exposure.outcome_status, exposure.contract_status,
           exposure.delivery_status, exposure.valuation_inclusion_flag,
           exposure.absolute_gross_mwh, contracts.risk_inclusion_flag
    FROM contract_exposures AS exposure JOIN contracts USING (contract_id)
    UNION ALL
    SELECT exposure.run_id, 'COMMODITY', markets.commodity,
           exposure.outcome_status, exposure.contract_status,
           exposure.delivery_status, exposure.valuation_inclusion_flag,
           exposure.absolute_gross_mwh, contracts.risk_inclusion_flag
    FROM contract_exposures AS exposure
    JOIN contracts USING (contract_id) JOIN markets USING (market_id)
    UNION ALL
    SELECT exposure.run_id, 'MARKET', exposure.market_id,
           exposure.outcome_status, exposure.contract_status,
           exposure.delivery_status, exposure.valuation_inclusion_flag,
           exposure.absolute_gross_mwh, contracts.risk_inclusion_flag
    FROM contract_exposures AS exposure JOIN contracts USING (contract_id)
    UNION ALL
    SELECT exposure.run_id, 'DIRECTION', exposure.direction,
           exposure.outcome_status, exposure.contract_status,
           exposure.delivery_status, exposure.valuation_inclusion_flag,
           exposure.absolute_gross_mwh, contracts.risk_inclusion_flag
    FROM contract_exposures AS exposure JOIN contracts USING (contract_id)
    UNION ALL
    SELECT exposure.run_id, 'CONTRACT_STATUS', exposure.contract_status,
           exposure.outcome_status, exposure.contract_status,
           exposure.delivery_status, exposure.valuation_inclusion_flag,
           exposure.absolute_gross_mwh, contracts.risk_inclusion_flag
    FROM contract_exposures AS exposure JOIN contracts USING (contract_id)
), grouped AS (
    SELECT
        run_id, aggregation_level, aggregation_key, COUNT(*) AS member_count,
        SUM(CASE WHEN risk_inclusion_flag = 1 AND contract_status = 'OPEN'
            AND delivery_status IN ('PRE_DELIVERY', 'IN_DELIVERY')
            AND absolute_gross_mwh > 0 THEN 1 ELSE 0 END) AS active_count,
        SUM(CASE WHEN risk_inclusion_flag = 1 AND contract_status = 'OPEN'
            AND delivery_status IN ('PRE_DELIVERY', 'IN_DELIVERY')
            AND absolute_gross_mwh > 0 AND outcome_status = 'VALUED'
            AND valuation_inclusion_flag = 1 THEN 1 ELSE 0 END) AS valued_count,
        SUM(CASE WHEN risk_inclusion_flag = 1 AND contract_status = 'OPEN'
            AND delivery_status IN ('PRE_DELIVERY', 'IN_DELIVERY')
            AND absolute_gross_mwh > 0 AND outcome_status = 'UNSUPPORTED'
            THEN 1 ELSE 0 END) AS unsupported_count,
        SUM(CASE WHEN risk_inclusion_flag = 1 AND contract_status = 'OPEN'
            AND delivery_status IN ('PRE_DELIVERY', 'IN_DELIVERY')
            AND absolute_gross_mwh > 0 AND (
                outcome_status IN ('BLOCKED', 'EXCLUDED')
                OR (outcome_status = 'VALUED' AND valuation_inclusion_flag = 0)
            ) THEN 1 ELSE 0 END) AS blocked_count,
        SUM(CASE WHEN NOT (risk_inclusion_flag = 1
            AND contract_status = 'OPEN'
            AND delivery_status IN ('PRE_DELIVERY', 'IN_DELIVERY')
            AND absolute_gross_mwh > 0) THEN 1 ELSE 0 END) AS inactive_count,
        SUM(CASE WHEN NOT (risk_inclusion_flag = 1
            AND contract_status = 'OPEN'
            AND delivery_status IN ('PRE_DELIVERY', 'IN_DELIVERY')
            AND absolute_gross_mwh > 0)
            AND outcome_status = 'VALUED' AND absolute_gross_mwh > 0
            THEN 1 ELSE 0 END) AS out_of_scope_valued_count
    FROM exposure_groups
    GROUP BY run_id, aggregation_level, aggregation_key
), classified AS (
    SELECT *, CASE
        WHEN blocked_count > 0 OR out_of_scope_valued_count > 0 THEN 'BLOCKED'
        WHEN valued_count > 0 AND unsupported_count > 0 THEN 'PARTIALLY_MEASURED'
        WHEN valued_count > 0 THEN 'FULLY_MEASURED'
        WHEN unsupported_count > 0 THEN 'UNSUPPORTED_ACTIVE'
        WHEN member_count > 0 THEN 'EXCLUDED_INACTIVE'
        ELSE 'NO_ACTIVE_EXPOSURE'
    END AS coverage_status
    FROM grouped
)
INSERT INTO historical_risk_group_coverage (
    run_id, aggregation_level, aggregation_key, coverage_status,
    coverage_policy_version,
    member_contract_count, active_risk_bearing_count, valued_active_count,
    unsupported_active_count, blocked_active_count, excluded_inactive_count,
    out_of_scope_valued_count
)
SELECT
    classified.run_id, classified.aggregation_level,
    classified.aggregation_key, classified.coverage_status,
    'stage5c-coverage-1.0',
    classified.member_count, classified.active_count, classified.valued_count,
    classified.unsupported_count, classified.blocked_count,
    classified.inactive_count, classified.out_of_scope_valued_count
FROM classified
JOIN historical_risk_run_summary USING (run_id)
WHERE historical_risk_run_summary.coverage_status IN ('FULL', 'PARTIAL')
ON CONFLICT (run_id, aggregation_level, aggregation_key) DO UPDATE SET
    coverage_status = excluded.coverage_status,
    member_contract_count = excluded.member_contract_count,
    active_risk_bearing_count = excluded.active_risk_bearing_count,
    valued_active_count = excluded.valued_active_count,
    unsupported_active_count = excluded.unsupported_active_count,
    blocked_active_count = excluded.blocked_active_count,
    excluded_inactive_count = excluded.excluded_inactive_count,
    out_of_scope_valued_count = excluded.out_of_scope_valued_count;

WITH first_scenario_groups AS (
    SELECT aggregation.*
    FROM pnl_aggregations AS aggregation
    WHERE aggregation.scenario_index = (
        SELECT MIN(scenario_index)
        FROM pnl_scenarios
        WHERE run_id = aggregation.run_id
    )
), fallback AS (
    SELECT
        groups.*,
        groups.blocked_contract_count + groups.excluded_contract_count
            AS conservative_blocked_count,
        CASE
            WHEN groups.blocked_contract_count + groups.excluded_contract_count > 0
                THEN 'BLOCKED'
            WHEN groups.valued_contract_count > 0
                AND groups.unsupported_contract_count > 0
                THEN 'PARTIALLY_MEASURED'
            WHEN groups.valued_contract_count > 0 THEN 'FULLY_MEASURED'
            WHEN groups.unsupported_contract_count > 0 THEN 'UNSUPPORTED_ACTIVE'
            WHEN groups.contract_count = 0 THEN 'NO_ACTIVE_EXPOSURE'
            ELSE 'BLOCKED'
        END AS coverage_status
    FROM first_scenario_groups AS groups
    JOIN historical_risk_run_summary USING (run_id)
    WHERE historical_risk_run_summary.coverage_status IN ('FULL', 'PARTIAL')
        AND NOT EXISTS (
            SELECT 1
            FROM historical_risk_group_coverage AS coverage
            WHERE coverage.run_id = groups.run_id
                AND coverage.aggregation_level = groups.aggregation_level
                AND coverage.aggregation_key = groups.aggregation_key
        )
)
INSERT INTO historical_risk_group_coverage (
    run_id, aggregation_level, aggregation_key, coverage_status,
    coverage_policy_version, member_contract_count,
    active_risk_bearing_count, valued_active_count,
    unsupported_active_count, blocked_active_count,
    excluded_inactive_count, out_of_scope_valued_count
)
SELECT
    run_id, aggregation_level, aggregation_key, coverage_status,
    'stage5c-coverage-1.0', contract_count,
    valued_contract_count + unsupported_contract_count
        + conservative_blocked_count,
    valued_contract_count, unsupported_contract_count,
    conservative_blocked_count, 0, 0
FROM fallback
WHERE 1
ON CONFLICT (run_id, aggregation_level, aggregation_key) DO NOTHING;

CREATE VIEW IF NOT EXISTS historical_var_es_reporting AS
SELECT
    result.run_id, result.aggregation_level, result.aggregation_key,
    result.currency, result.confidence_level, result.observation_count,
    result.tail_observation_mass, coverage.coverage_status,
    CASE
        WHEN coverage.coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED')
            THEN result.value_at_risk_loss
        WHEN coverage.coverage_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND ABS(result.value_at_risk_loss) <= result.reconciliation_tolerance
            THEN 0.0
        ELSE NULL
    END AS value_at_risk_loss,
    CASE
        WHEN coverage.coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED')
            THEN result.expected_shortfall_loss
        WHEN coverage.coverage_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND ABS(result.expected_shortfall_loss) <= result.reconciliation_tolerance
            THEN 0.0
        ELSE NULL
    END AS expected_shortfall_loss,
    CASE
        WHEN coverage.coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED')
            THEN result.var_boundary_pnl
        WHEN coverage.coverage_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND ABS(result.var_boundary_pnl) <= result.reconciliation_tolerance
            THEN 0.0
        ELSE NULL
    END AS var_boundary_pnl,
    CASE
        WHEN coverage.coverage_status IN ('FULLY_MEASURED', 'PARTIALLY_MEASURED')
            THEN result.es_tail_mean_pnl
        WHEN coverage.coverage_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND ABS(result.es_tail_mean_pnl) <= result.reconciliation_tolerance
            THEN 0.0
        ELSE NULL
    END AS es_tail_mean_pnl,
    result.reconciliation_tolerance
FROM historical_var_es AS result
LEFT JOIN historical_risk_group_coverage AS coverage
    ON coverage.run_id = result.run_id
    AND coverage.aggregation_level = result.aggregation_level
    AND coverage.aggregation_key = result.aggregation_key;

CREATE VIEW IF NOT EXISTS historical_risk_group_coverage_reconciliation AS
WITH coverage_counts AS (
    SELECT run_id, COUNT(*) AS actual_coverage_group_count
    FROM historical_risk_group_coverage GROUP BY run_id
), result_counts AS (
    SELECT run_id, COUNT(*) AS actual_result_count,
           COUNT(DISTINCT aggregation_level || ':' || aggregation_key)
               AS actual_result_group_count
    FROM historical_var_es GROUP BY run_id
), invalid_coverage AS (
    SELECT result.run_id, COUNT(*) AS invalid_result_count
    FROM historical_var_es AS result
    LEFT JOIN historical_risk_group_coverage AS coverage
        ON coverage.run_id = result.run_id
        AND coverage.aggregation_level = result.aggregation_level
        AND coverage.aggregation_key = result.aggregation_key
    LEFT JOIN historical_var_es_reporting AS report
        ON report.run_id = result.run_id
        AND report.aggregation_level = result.aggregation_level
        AND report.aggregation_key = result.aggregation_key
        AND report.currency = result.currency
        AND report.confidence_level = result.confidence_level
    WHERE coverage.coverage_status IS NULL
        OR coverage.coverage_status = 'BLOCKED'
        OR (coverage.coverage_status IN ('UNSUPPORTED_ACTIVE', 'BLOCKED')
            AND report.value_at_risk_loss IS NOT NULL)
        OR (coverage.coverage_status IN ('EXCLUDED_INACTIVE', 'NO_ACTIVE_EXPOSURE')
            AND (
                ABS(result.value_at_risk_loss) > result.reconciliation_tolerance
                OR ABS(result.expected_shortfall_loss) > result.reconciliation_tolerance
                OR ABS(result.var_boundary_pnl) > result.reconciliation_tolerance
                OR ABS(result.es_tail_mean_pnl) > result.reconciliation_tolerance
            ))
    GROUP BY result.run_id
)
SELECT
    summary.run_id, summary.coverage_status,
    summary.aggregation_group_count,
    COALESCE(coverage_counts.actual_coverage_group_count, 0)
        AS actual_coverage_group_count,
    summary.result_count,
    COALESCE(result_counts.actual_result_count, 0) AS actual_result_count,
    COALESCE(result_counts.actual_result_group_count, 0)
        AS actual_result_group_count,
    COALESCE(invalid_coverage.invalid_result_count, 0) AS invalid_result_count,
    CASE
        WHEN summary.coverage_status = 'FAILED'
            AND summary.result_count = 0
            AND COALESCE(result_counts.actual_result_count, 0) = 0 THEN 1
        WHEN summary.coverage_status IN ('FULL', 'PARTIAL')
            AND summary.aggregation_group_count
                = COALESCE(coverage_counts.actual_coverage_group_count, 0)
            AND summary.aggregation_group_count
                = COALESCE(result_counts.actual_result_group_count, 0)
            AND summary.result_count = COALESCE(result_counts.actual_result_count, 0)
            AND summary.result_count = summary.aggregation_group_count * 4
            AND COALESCE(invalid_coverage.invalid_result_count, 0) = 0 THEN 1
        ELSE 0
    END AS is_reconciled
FROM historical_risk_run_summary AS summary
LEFT JOIN coverage_counts USING (run_id)
LEFT JOIN result_counts USING (run_id)
LEFT JOIN invalid_coverage USING (run_id);

COMMIT;