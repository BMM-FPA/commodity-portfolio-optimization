PRAGMA foreign_keys = ON;

DROP TRIGGER IF EXISTS trg_valuation_run_manifest_consistency;

CREATE TRIGGER IF NOT EXISTS trg_valuation_run_manifest_consistency
BEFORE INSERT ON valuation_runs
WHEN NOT EXISTS (
    SELECT 1
    FROM run_manifest
    WHERE run_id = NEW.run_id
        AND stage = '4.2'
        AND configuration_version = 'stage4-2.0'
        AND configuration_version = NEW.configuration_version
)
BEGIN
    SELECT RAISE(
        ABORT,
        'Valuation run must match its Stage 4.2 run manifest'
    );
END;

CREATE UNIQUE INDEX IF NOT EXISTS idx_valuation_runs_run_date
    ON valuation_runs(run_id, valuation_date);

CREATE TABLE IF NOT EXISTS valuation_run_summary (
    run_id TEXT PRIMARY KEY,
    coverage_status TEXT NOT NULL CHECK (
        coverage_status IN ('FULL', 'PARTIAL', 'FAILED')
    ),
    policy_version TEXT NOT NULL
        CHECK (policy_version = 'stage4-2.0'),
    completed_at TEXT NOT NULL,
    selected_contract_count INTEGER NOT NULL
        CHECK (selected_contract_count >= 0),
    valued_contract_count INTEGER NOT NULL
        CHECK (valued_contract_count >= 0),
    excluded_contract_count INTEGER NOT NULL
        CHECK (excluded_contract_count >= 0),
    unsupported_contract_count INTEGER NOT NULL
        CHECK (unsupported_contract_count >= 0),
    blocked_contract_count INTEGER NOT NULL
        CHECK (blocked_contract_count >= 0),
    CHECK (
        selected_contract_count = valued_contract_count
            + excluded_contract_count
            + unsupported_contract_count
            + blocked_contract_count
    ),
    CHECK (
        (coverage_status = 'FULL'
            AND unsupported_contract_count = 0
            AND blocked_contract_count = 0)
        OR (coverage_status = 'PARTIAL'
            AND unsupported_contract_count > 0
            AND blocked_contract_count = 0)
        OR coverage_status = 'FAILED'
    ),
    FOREIGN KEY (run_id) REFERENCES valuation_runs(run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS valuation_contract_results (
    run_id TEXT NOT NULL,
    contract_id TEXT NOT NULL,
    outcome_status TEXT NOT NULL CHECK (
        outcome_status IN ('VALUED', 'EXCLUDED', 'UNSUPPORTED', 'BLOCKED')
    ),
    method_code TEXT,
    policy_version TEXT NOT NULL
        CHECK (policy_version = 'stage4-2.0'),
    reason TEXT,
    total_value_eur REAL,
    total_value_chf REAL,
    PRIMARY KEY (run_id, contract_id),
    CHECK (
        (outcome_status = 'VALUED'
            AND method_code = 'UNDISCOUNTED_FORWARD_MARK'
            AND reason IS NULL
            AND total_value_eur IS NOT NULL
            AND total_value_chf IS NOT NULL)
        OR (outcome_status IN ('EXCLUDED', 'UNSUPPORTED', 'BLOCKED')
            AND method_code IS NULL
            AND reason IS NOT NULL
            AND length(trim(reason)) > 0
            AND total_value_eur IS NULL
            AND total_value_chf IS NULL)
    ),
    FOREIGN KEY (run_id) REFERENCES valuation_runs(run_id) ON DELETE CASCADE,
    FOREIGN KEY (contract_id) REFERENCES contracts(contract_id)
);

CREATE TABLE IF NOT EXISTS valuation_delivery_results (
    run_id TEXT NOT NULL,
    contract_id TEXT NOT NULL,
    valuation_date TEXT NOT NULL,
    delivery_month TEXT NOT NULL,
    market_id TEXT NOT NULL,
    quantity_mwh REAL NOT NULL CHECK (quantity_mwh > 0),
    fixed_price_eur_mwh REAL NOT NULL CHECK (fixed_price_eur_mwh > 0),
    forward_price_eur_mwh REAL NOT NULL CHECK (forward_price_eur_mwh > 0),
    direction_sign INTEGER NOT NULL CHECK (direction_sign IN (-1, 1)),
    fx_date TEXT NOT NULL,
    fx_rate_chf_per_eur REAL NOT NULL CHECK (fx_rate_chf_per_eur > 0),
    value_eur REAL NOT NULL,
    value_chf REAL NOT NULL,
    PRIMARY KEY (run_id, contract_id, delivery_month),
    FOREIGN KEY (run_id, contract_id)
        REFERENCES valuation_contract_results(run_id, contract_id)
        ON DELETE CASCADE,
    FOREIGN KEY (contract_id, delivery_month)
        REFERENCES contract_delivery_periods(contract_id, delivery_month),
    FOREIGN KEY (run_id, valuation_date)
        REFERENCES valuation_runs(run_id, valuation_date),
    FOREIGN KEY (valuation_date, market_id, delivery_month)
        REFERENCES forward_curves(valuation_date, market_id, delivery_month),
    FOREIGN KEY (fx_date) REFERENCES fx_rates(fx_date)
);

CREATE INDEX IF NOT EXISTS idx_valuation_contract_results_status
    ON valuation_contract_results(run_id, outcome_status);
CREATE INDEX IF NOT EXISTS idx_valuation_delivery_results_market_month
    ON valuation_delivery_results(run_id, market_id, delivery_month);

CREATE TRIGGER IF NOT EXISTS trg_valuation_delivery_requires_valued_contract
BEFORE INSERT ON valuation_delivery_results
WHEN NOT EXISTS (
    SELECT 1
    FROM valuation_contract_results
    WHERE run_id = NEW.run_id
        AND contract_id = NEW.contract_id
        AND outcome_status = 'VALUED'
)
BEGIN
    SELECT RAISE(
        ABORT,
        'Delivery results require a VALUED contract result'
    );
END;

CREATE TRIGGER IF NOT EXISTS trg_valuation_delivery_fx_date_matches_run
BEFORE INSERT ON valuation_delivery_results
WHEN NEW.fx_date <> NEW.valuation_date
    OR NOT EXISTS (
        SELECT 1
        FROM fx_rates
        WHERE fx_date = NEW.fx_date
            AND quote_convention = 'CHF_PER_EUR'
            AND rate_chf_per_eur = NEW.fx_rate_chf_per_eur
    )
BEGIN
    SELECT RAISE(
        ABORT,
        'Delivery FX must match the run valuation-date CHF_PER_EUR rate'
    );
END;

CREATE TRIGGER IF NOT EXISTS trg_valuation_run_summary_lifecycle
BEFORE INSERT ON valuation_run_summary
WHEN (
        NEW.coverage_status = 'FAILED'
        AND NOT EXISTS (
            SELECT 1
            FROM run_manifest
            JOIN valuation_runs USING (run_id)
            WHERE run_manifest.run_id = NEW.run_id
                AND run_manifest.run_status = 'FAILED'
        )
    )
    OR (
        NEW.coverage_status IN ('FULL', 'PARTIAL')
        AND NOT EXISTS (
            SELECT 1
            FROM run_manifest
            JOIN valuation_runs USING (run_id)
            WHERE run_manifest.run_id = NEW.run_id
                AND run_manifest.run_status = 'SUCCESS'
        )
    )
    OR (
        NEW.coverage_status = 'PARTIAL'
        AND NEW.unsupported_contract_count = 0
    )
    OR (
        NEW.coverage_status = 'FULL'
        AND NEW.unsupported_contract_count > 0
    )
    OR (
        NEW.coverage_status = 'FAILED'
        AND NOT EXISTS (
            SELECT 1
            FROM validation_results
            WHERE run_id = NEW.run_id
                AND severity = 'BLOCKING'
                AND status = 'FAIL'
        )
    )
BEGIN
    SELECT RAISE(
        ABORT,
        'Coverage status must agree with control evidence and run status'
    );
END;

CREATE VIEW IF NOT EXISTS valuation_run_reconciliation AS
WITH actual_counts AS (
    SELECT
        run_id,
        COUNT(*) AS actual_selected_contract_count,
        SUM(CASE WHEN outcome_status = 'VALUED' THEN 1 ELSE 0 END)
            AS actual_valued_contract_count,
        SUM(CASE WHEN outcome_status = 'EXCLUDED' THEN 1 ELSE 0 END)
            AS actual_excluded_contract_count,
        SUM(CASE WHEN outcome_status = 'UNSUPPORTED' THEN 1 ELSE 0 END)
            AS actual_unsupported_contract_count,
        SUM(CASE WHEN outcome_status = 'BLOCKED' THEN 1 ELSE 0 END)
            AS actual_blocked_contract_count
    FROM valuation_contract_results
    GROUP BY run_id
),
delivery_counts AS (
    SELECT run_id, contract_id, COUNT(*) AS delivery_result_count
    FROM valuation_delivery_results
    GROUP BY run_id, contract_id
),
valued_contract_delivery_checks AS (
    SELECT
        results.run_id,
        SUM(
            CASE
                WHEN results.outcome_status = 'VALUED'
                    AND COALESCE(delivery_counts.delivery_result_count, 0) = 0
                THEN 1 ELSE 0
            END
        ) AS valued_contracts_without_delivery_results,
        SUM(
            CASE
                WHEN results.outcome_status <> 'VALUED'
                    AND COALESCE(delivery_counts.delivery_result_count, 0) > 0
                THEN 1 ELSE 0
            END
        ) AS non_valued_contracts_with_delivery_results
    FROM valuation_contract_results AS results
    LEFT JOIN delivery_counts
        ON delivery_counts.run_id = results.run_id
        AND delivery_counts.contract_id = results.contract_id
    GROUP BY results.run_id
)
SELECT
    summary.run_id,
    summary.coverage_status,
    summary.selected_contract_count,
    COALESCE(actual_counts.actual_selected_contract_count, 0)
        AS actual_selected_contract_count,
    summary.valued_contract_count,
    COALESCE(actual_counts.actual_valued_contract_count, 0)
        AS actual_valued_contract_count,
    summary.excluded_contract_count,
    COALESCE(actual_counts.actual_excluded_contract_count, 0)
        AS actual_excluded_contract_count,
    summary.unsupported_contract_count,
    COALESCE(actual_counts.actual_unsupported_contract_count, 0)
        AS actual_unsupported_contract_count,
    summary.blocked_contract_count,
    COALESCE(actual_counts.actual_blocked_contract_count, 0)
        AS actual_blocked_contract_count,
    COALESCE(
        delivery_checks.valued_contracts_without_delivery_results, 0
    ) AS valued_contracts_without_delivery_results,
    COALESCE(
        delivery_checks.non_valued_contracts_with_delivery_results, 0
    ) AS non_valued_contracts_with_delivery_results,
    CASE
        WHEN summary.selected_contract_count
                = COALESCE(actual_counts.actual_selected_contract_count, 0)
            AND summary.valued_contract_count
                = COALESCE(actual_counts.actual_valued_contract_count, 0)
            AND summary.excluded_contract_count
                = COALESCE(actual_counts.actual_excluded_contract_count, 0)
            AND summary.unsupported_contract_count
                = COALESCE(actual_counts.actual_unsupported_contract_count, 0)
            AND summary.blocked_contract_count
                = COALESCE(actual_counts.actual_blocked_contract_count, 0)
            AND COALESCE(
                delivery_checks.valued_contracts_without_delivery_results, 0
            ) = 0
            AND COALESCE(
                delivery_checks.non_valued_contracts_with_delivery_results, 0
            ) = 0
        THEN 1 ELSE 0
    END AS is_reconciled
FROM valuation_run_summary AS summary
LEFT JOIN actual_counts USING (run_id)
LEFT JOIN valued_contract_delivery_checks AS delivery_checks USING (run_id);
