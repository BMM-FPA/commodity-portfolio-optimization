PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS exposure_run_summary (
    run_id TEXT PRIMARY KEY,
    coverage_status TEXT NOT NULL CHECK (
        coverage_status IN ('FULL', 'PARTIAL', 'FAILED')
    ),
    policy_version TEXT NOT NULL CHECK (policy_version = 'stage5a-1.0'),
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
    contract_exposure_count INTEGER NOT NULL
        CHECK (contract_exposure_count >= 0),
    aggregation_count INTEGER NOT NULL
        CHECK (aggregation_count >= 0),
    net_mwh REAL NOT NULL,
    net_value_eur REAL,
    net_value_chf REAL,
    blocking_control_count INTEGER NOT NULL
        CHECK (blocking_control_count >= 0),
    is_reconciled INTEGER NOT NULL CHECK (is_reconciled IN (0, 1)),
    CHECK (
        selected_contract_count = valued_contract_count
            + excluded_contract_count
            + unsupported_contract_count
            + blocked_contract_count
    ),
    CHECK (
        selected_contract_count = contract_exposure_count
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
    CHECK (
        (coverage_status = 'FAILED' AND is_reconciled = 0)
        OR (coverage_status <> 'FAILED' AND is_reconciled IN (0, 1))
    ),
    FOREIGN KEY (run_id) REFERENCES valuation_runs(run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS contract_exposures (
    run_id TEXT NOT NULL,
    contract_id TEXT NOT NULL,
    portfolio_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    commodity TEXT NOT NULL CHECK (commodity IN ('POWER', 'GAS')),
    market_id TEXT NOT NULL,
    contract_type TEXT NOT NULL CHECK (
        contract_type IN (
            'FIXED_PRICE_FORWARD',
            'FLOATING_PRICE',
            'COMMODITY_SWAP',
            'EUROPEAN_CALL',
            'EUROPEAN_PUT',
            'SHAPED',
            'VOLUME_FLEXIBLE',
            'TAKE_OR_PAY',
            'LOCATION_BASIS'
        )
    ),
    contract_status TEXT NOT NULL CHECK (
        contract_status IN ('OPEN', 'SETTLED', 'EXPIRED', 'TERMINATED')
    ),
    delivery_status TEXT NOT NULL CHECK (
        delivery_status IN (
            'PRE_DELIVERY',
            'IN_DELIVERY',
            'COMPLETED',
            'NOT_APPLICABLE'
        )
    ),
    direction TEXT NOT NULL CHECK (direction IN ('BUY', 'SELL')),
    maturity_bucket TEXT NOT NULL,
    outcome_status TEXT NOT NULL CHECK (
        outcome_status IN ('VALUED', 'EXCLUDED', 'UNSUPPORTED', 'BLOCKED')
    ),
    valuation_inclusion_flag INTEGER NOT NULL CHECK (
        valuation_inclusion_flag IN (0, 1)
    ),
    buy_quantity_mwh REAL NOT NULL CHECK (buy_quantity_mwh >= 0),
    sell_quantity_mwh REAL NOT NULL CHECK (sell_quantity_mwh >= 0),
    gross_positive_mwh REAL NOT NULL,
    gross_negative_mwh REAL NOT NULL,
    net_mwh REAL NOT NULL,
    absolute_gross_mwh REAL NOT NULL
        CHECK (absolute_gross_mwh >= 0),
    gross_positive_value_eur REAL,
    gross_negative_value_eur REAL,
    net_value_eur REAL,
    net_value_chf REAL,
    blocking_reason TEXT,
    PRIMARY KEY (run_id, contract_id),
    CHECK (
        gross_positive_mwh >= 0
        AND gross_negative_mwh <= 0
        AND net_mwh = gross_positive_mwh + gross_negative_mwh
        AND absolute_gross_mwh = buy_quantity_mwh + sell_quantity_mwh
        AND gross_negative_mwh = -sell_quantity_mwh
        AND gross_positive_mwh = buy_quantity_mwh
    ),
    CHECK (
        (outcome_status = 'VALUED'
            AND gross_positive_value_eur IS NOT NULL
            AND gross_negative_value_eur IS NOT NULL
            AND net_value_eur IS NOT NULL
            AND net_value_chf IS NOT NULL
            AND blocking_reason IS NULL)
        OR (outcome_status IN ('EXCLUDED', 'UNSUPPORTED', 'BLOCKED')
            AND gross_positive_value_eur IS NULL
            AND gross_negative_value_eur IS NULL
            AND net_value_eur IS NULL
            AND net_value_chf IS NULL)
    ),
    FOREIGN KEY (run_id) REFERENCES valuation_runs(run_id) ON DELETE CASCADE,
    FOREIGN KEY (contract_id) REFERENCES contracts(contract_id),
    FOREIGN KEY (portfolio_id) REFERENCES portfolios(portfolio_id),
    FOREIGN KEY (market_id) REFERENCES markets(market_id),
    FOREIGN KEY (run_id, contract_id)
        REFERENCES valuation_contract_results(run_id, contract_id)
);

CREATE TABLE IF NOT EXISTS exposure_aggregations (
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
    commodity TEXT CHECK (commodity IN ('POWER', 'GAS')),
    contract_count INTEGER NOT NULL CHECK (contract_count >= 0),
    valued_contract_count INTEGER NOT NULL
        CHECK (valued_contract_count >= 0),
    excluded_contract_count INTEGER NOT NULL
        CHECK (excluded_contract_count >= 0),
    unsupported_contract_count INTEGER NOT NULL
        CHECK (unsupported_contract_count >= 0),
    blocked_contract_count INTEGER NOT NULL
        CHECK (blocked_contract_count >= 0),
    buy_quantity_mwh REAL NOT NULL CHECK (buy_quantity_mwh >= 0),
    sell_quantity_mwh REAL NOT NULL CHECK (sell_quantity_mwh >= 0),
    gross_positive_mwh REAL NOT NULL
        CHECK (gross_positive_mwh >= 0),
    gross_negative_mwh REAL NOT NULL
        CHECK (gross_negative_mwh <= 0),
    net_mwh REAL NOT NULL,
    absolute_gross_mwh REAL NOT NULL
        CHECK (absolute_gross_mwh >= 0),
    gross_positive_value_eur REAL,
    gross_negative_value_eur REAL,
    net_value_eur REAL,
    net_value_chf REAL,
    PRIMARY KEY (run_id, aggregation_level, aggregation_key),
    CHECK (
        contract_count = valued_contract_count
            + excluded_contract_count
            + unsupported_contract_count
            + blocked_contract_count
    ),
    CHECK (
        gross_positive_mwh = buy_quantity_mwh
        AND gross_negative_mwh = -sell_quantity_mwh
        AND net_mwh = gross_positive_mwh + gross_negative_mwh
        AND absolute_gross_mwh = buy_quantity_mwh + sell_quantity_mwh
    ),
    FOREIGN KEY (run_id) REFERENCES valuation_runs(run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS exposure_control_results (
    run_id TEXT NOT NULL,
    control_name TEXT NOT NULL CHECK (length(trim(control_name)) > 0),
    dataset_name TEXT NOT NULL CHECK (length(trim(dataset_name)) > 0),
    severity TEXT NOT NULL CHECK (
        severity IN ('INFO', 'WARNING', 'BLOCKING')
    ),
    expected_value TEXT,
    observed_value TEXT,
    status TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL', 'WARN')),
    exception_message TEXT,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (run_id, control_name, dataset_name),
    FOREIGN KEY (run_id) REFERENCES valuation_runs(run_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_contract_exposures_contract_status
    ON contract_exposures(run_id, contract_status);
CREATE INDEX IF NOT EXISTS idx_contract_exposures_portfolio_book
    ON contract_exposures(run_id, portfolio_id, book_id);
CREATE INDEX IF NOT EXISTS idx_contract_exposures_commodity_market
    ON contract_exposures(run_id, commodity, market_id);
CREATE INDEX IF NOT EXISTS idx_contract_exposures_direction
    ON contract_exposures(run_id, direction);
CREATE INDEX IF NOT EXISTS idx_exposure_aggregations_level_key
    ON exposure_aggregations(run_id, aggregation_level, aggregation_key);

CREATE TRIGGER IF NOT EXISTS trg_contract_exposure_valuation_outcome
BEFORE INSERT ON contract_exposures
WHEN NOT EXISTS (
    SELECT 1
    FROM valuation_contract_results
    WHERE run_id = NEW.run_id
        AND contract_id = NEW.contract_id
        AND outcome_status = NEW.outcome_status
)
BEGIN
    SELECT RAISE(
        ABORT,
        'Contract exposure outcome must match the Stage 4 valuation result'
    );
END;

CREATE TRIGGER IF NOT EXISTS trg_exposure_summary_blocking_evidence
BEFORE INSERT ON exposure_run_summary
WHEN NEW.coverage_status = 'FAILED'
    AND NOT EXISTS (
        SELECT 1
        FROM exposure_control_results
        WHERE run_id = NEW.run_id
            AND severity = 'BLOCKING'
            AND status = 'FAIL'
    )
BEGIN
    SELECT RAISE(
        ABORT,
        'FAILED exposure coverage requires blocking control evidence'
    );
END;

CREATE VIEW IF NOT EXISTS exposure_run_reconciliation AS
WITH contract_totals AS (
    SELECT
        run_id,
        COUNT(*) AS actual_contract_exposure_count,
        SUM(CASE WHEN outcome_status = 'VALUED' THEN 1 ELSE 0 END)
            AS actual_valued_contract_count,
        SUM(CASE WHEN outcome_status = 'EXCLUDED' THEN 1 ELSE 0 END)
            AS actual_excluded_contract_count,
        SUM(CASE WHEN outcome_status = 'UNSUPPORTED' THEN 1 ELSE 0 END)
            AS actual_unsupported_contract_count,
        SUM(CASE WHEN outcome_status = 'BLOCKED' THEN 1 ELSE 0 END)
            AS actual_blocked_contract_count,
        SUM(net_mwh) AS actual_net_mwh,
        SUM(COALESCE(net_value_eur, 0)) AS actual_net_value_eur,
        SUM(COALESCE(net_value_chf, 0)) AS actual_net_value_chf
    FROM contract_exposures
    GROUP BY run_id
),
portfolio_totals AS (
    SELECT
        run_id,
        SUM(contract_count) AS portfolio_contract_count,
        SUM(valued_contract_count) AS portfolio_valued_contract_count,
        SUM(excluded_contract_count) AS portfolio_excluded_contract_count,
        SUM(unsupported_contract_count) AS portfolio_unsupported_contract_count,
        SUM(blocked_contract_count) AS portfolio_blocked_contract_count,
        SUM(net_mwh) AS portfolio_net_mwh,
        SUM(COALESCE(net_value_eur, 0)) AS portfolio_net_value_eur,
        SUM(COALESCE(net_value_chf, 0)) AS portfolio_net_value_chf
    FROM exposure_aggregations
    WHERE aggregation_level = 'PORTFOLIO'
    GROUP BY run_id
)
SELECT
    summary.run_id,
    summary.coverage_status,
    summary.selected_contract_count,
    COALESCE(contract_totals.actual_contract_exposure_count, 0)
        AS actual_contract_exposure_count,
    summary.valued_contract_count,
    COALESCE(contract_totals.actual_valued_contract_count, 0)
        AS actual_valued_contract_count,
    summary.excluded_contract_count,
    COALESCE(contract_totals.actual_excluded_contract_count, 0)
        AS actual_excluded_contract_count,
    summary.unsupported_contract_count,
    COALESCE(contract_totals.actual_unsupported_contract_count, 0)
        AS actual_unsupported_contract_count,
    summary.blocked_contract_count,
    COALESCE(contract_totals.actual_blocked_contract_count, 0)
        AS actual_blocked_contract_count,
    summary.net_mwh,
    COALESCE(contract_totals.actual_net_mwh, 0) AS actual_net_mwh,
    summary.net_value_eur,
    COALESCE(contract_totals.actual_net_value_eur, 0)
        AS actual_net_value_eur,
    summary.net_value_chf,
    COALESCE(contract_totals.actual_net_value_chf, 0)
        AS actual_net_value_chf,
    CASE
        WHEN summary.selected_contract_count
                = COALESCE(contract_totals.actual_contract_exposure_count, 0)
            AND summary.valued_contract_count
                = COALESCE(contract_totals.actual_valued_contract_count, 0)
            AND summary.excluded_contract_count
                = COALESCE(contract_totals.actual_excluded_contract_count, 0)
            AND summary.unsupported_contract_count
                = COALESCE(contract_totals.actual_unsupported_contract_count, 0)
            AND summary.blocked_contract_count
                = COALESCE(contract_totals.actual_blocked_contract_count, 0)
            AND ABS(summary.net_mwh - COALESCE(contract_totals.actual_net_mwh, 0))
                <= 0.000000001
            AND (
                (summary.net_value_eur IS NULL
                    AND COALESCE(contract_totals.actual_net_value_eur, 0) = 0)
                OR ABS(summary.net_value_eur
                    - COALESCE(contract_totals.actual_net_value_eur, 0))
                    <= 0.000000001
            )
            AND (
                (summary.net_value_chf IS NULL
                    AND COALESCE(contract_totals.actual_net_value_chf, 0) = 0)
                OR ABS(summary.net_value_chf
                    - COALESCE(contract_totals.actual_net_value_chf, 0))
                    <= 0.000000001
            )
        THEN 1 ELSE 0
    END AS is_reconciled
FROM exposure_run_summary AS summary
LEFT JOIN contract_totals USING (run_id)
LEFT JOIN portfolio_totals USING (run_id);
