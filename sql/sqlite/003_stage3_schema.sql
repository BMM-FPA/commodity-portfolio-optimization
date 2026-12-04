PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS portfolios (
    portfolio_id TEXT PRIMARY KEY,
    portfolio_name TEXT NOT NULL UNIQUE,
    reporting_currency TEXT NOT NULL CHECK (reporting_currency = 'CHF')
);

CREATE TABLE IF NOT EXISTS books (
    book_id TEXT PRIMARY KEY,
    portfolio_id TEXT NOT NULL,
    book_name TEXT NOT NULL UNIQUE,
    expected_contract_count INTEGER NOT NULL CHECK (expected_contract_count > 0),
    UNIQUE (portfolio_id, book_id),
    FOREIGN KEY (portfolio_id) REFERENCES portfolios(portfolio_id)
);

CREATE TABLE IF NOT EXISTS counterparties (
    counterparty_id TEXT PRIMARY KEY,
    counterparty_name TEXT NOT NULL UNIQUE,
    counterparty_category TEXT NOT NULL CHECK (
        counterparty_category IN (
            'UTILITY',
            'PRODUCER',
            'INDUSTRIAL',
            'TRADING_HOUSE',
            'FINANCIAL'
        )
    ),
    is_synthetic INTEGER NOT NULL CHECK (is_synthetic = 1)
);

CREATE TABLE IF NOT EXISTS hedge_relationships (
    hedge_relationship_id TEXT PRIMARY KEY,
    portfolio_id TEXT NOT NULL,
    relationship_type TEXT NOT NULL CHECK (
        relationship_type IN ('ECONOMIC', 'PORTFOLIO')
    ),
    description TEXT NOT NULL CHECK (length(trim(description)) > 0),
    FOREIGN KEY (portfolio_id) REFERENCES portfolios(portfolio_id)
);

CREATE TABLE IF NOT EXISTS contracts (
    contract_id TEXT PRIMARY KEY,
    portfolio_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    strategy TEXT NOT NULL CHECK (length(trim(strategy)) > 0),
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
    market_id TEXT NOT NULL,
    counterparty_id TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    delivery_start_month TEXT NOT NULL,
    delivery_end_month TEXT NOT NULL,
    nominal_period_quantity_mwh REAL NOT NULL
        CHECK (nominal_period_quantity_mwh > 0),
    quantity_unit TEXT NOT NULL CHECK (quantity_unit = 'MWh'),
    price_currency TEXT NOT NULL CHECK (price_currency = 'EUR'),
    price_unit TEXT NOT NULL CHECK (price_unit = 'EUR/MWh'),
    reporting_currency TEXT NOT NULL CHECK (reporting_currency = 'CHF'),
    maturity_bucket TEXT NOT NULL CHECK (
        maturity_bucket IN (
            '0-3_MONTHS',
            '4-12_MONTHS',
            '13-24_MONTHS',
            'NOT_APPLICABLE'
        )
    ),
    risk_inclusion_flag INTEGER NOT NULL CHECK (risk_inclusion_flag IN (0, 1)),
    valuation_inclusion_flag INTEGER NOT NULL
        CHECK (valuation_inclusion_flag IN (0, 1)),
    hedge_designation TEXT NOT NULL CHECK (
        hedge_designation IN ('NONE', 'ECONOMIC', 'PORTFOLIO')
    ),
    hedge_relationship_id TEXT,
    termination_date TEXT,
    CHECK (delivery_start_month <= delivery_end_month),
    CHECK (trade_date < delivery_start_month),
    CHECK (
        (contract_status = 'OPEN'
            AND delivery_status IN ('PRE_DELIVERY', 'IN_DELIVERY')
            AND maturity_bucket <> 'NOT_APPLICABLE')
        OR (contract_status IN ('SETTLED', 'EXPIRED')
            AND delivery_status = 'COMPLETED'
            AND maturity_bucket = 'NOT_APPLICABLE')
        OR (contract_status = 'TERMINATED'
            AND delivery_status = 'NOT_APPLICABLE'
            AND maturity_bucket = 'NOT_APPLICABLE')
    ),
    CHECK (
        (contract_status = 'OPEN')
        OR (risk_inclusion_flag = 0 AND valuation_inclusion_flag = 0)
    ),
    CHECK (
        (contract_status = 'TERMINATED' AND termination_date IS NOT NULL)
        OR (contract_status <> 'TERMINATED' AND termination_date IS NULL)
    ),
    CHECK (
        termination_date IS NULL OR termination_date >= trade_date
    ),
    CHECK (
        (hedge_designation = 'NONE' AND hedge_relationship_id IS NULL)
        OR (hedge_designation <> 'NONE' AND hedge_relationship_id IS NOT NULL)
    ),
    UNIQUE (contract_id, delivery_start_month, delivery_end_month),
    FOREIGN KEY (portfolio_id, book_id)
        REFERENCES books(portfolio_id, book_id),
    FOREIGN KEY (market_id) REFERENCES markets(market_id),
    FOREIGN KEY (counterparty_id) REFERENCES counterparties(counterparty_id),
    FOREIGN KEY (trade_date) REFERENCES calendar(calendar_date),
    FOREIGN KEY (delivery_start_month) REFERENCES delivery_months(delivery_month),
    FOREIGN KEY (delivery_end_month) REFERENCES delivery_months(delivery_month),
    FOREIGN KEY (hedge_relationship_id)
        REFERENCES hedge_relationships(hedge_relationship_id)
);

CREATE TABLE IF NOT EXISTS fixed_forward_terms (
    contract_id TEXT PRIMARY KEY,
    fixed_price_eur_mwh REAL NOT NULL CHECK (fixed_price_eur_mwh > 0),
    FOREIGN KEY (contract_id) REFERENCES contracts(contract_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS floating_price_terms (
    contract_id TEXT PRIMARY KEY,
    reference_market_id TEXT NOT NULL,
    reset_frequency TEXT NOT NULL CHECK (
        reset_frequency IN ('DAILY', 'MONTHLY', 'QUARTERLY')
    ),
    spread_eur_mwh REAL NOT NULL,
    FOREIGN KEY (contract_id) REFERENCES contracts(contract_id) ON DELETE CASCADE,
    FOREIGN KEY (reference_market_id) REFERENCES markets(market_id)
);

CREATE TABLE IF NOT EXISTS commodity_swap_terms (
    contract_id TEXT PRIMARY KEY,
    fixed_price_eur_mwh REAL NOT NULL CHECK (fixed_price_eur_mwh > 0),
    floating_market_id TEXT NOT NULL,
    payment_frequency TEXT NOT NULL CHECK (
        payment_frequency IN ('MONTHLY', 'QUARTERLY')
    ),
    FOREIGN KEY (contract_id) REFERENCES contracts(contract_id) ON DELETE CASCADE,
    FOREIGN KEY (floating_market_id) REFERENCES markets(market_id)
);

CREATE TABLE IF NOT EXISTS option_terms (
    contract_id TEXT PRIMARY KEY,
    option_right TEXT NOT NULL CHECK (option_right IN ('CALL', 'PUT')),
    exercise_style TEXT NOT NULL CHECK (exercise_style = 'EUROPEAN'),
    strike_eur_mwh REAL NOT NULL CHECK (strike_eur_mwh > 0),
    expiry_date TEXT NOT NULL,
    settlement_style TEXT NOT NULL CHECK (
        settlement_style IN ('CASH', 'PHYSICAL')
    ),
    synthetic_premium_eur_mwh REAL NOT NULL
        CHECK (synthetic_premium_eur_mwh >= 0),
    FOREIGN KEY (contract_id) REFERENCES contracts(contract_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS shaped_contract_terms (
    contract_id TEXT PRIMARY KEY,
    profile_code TEXT NOT NULL CHECK (
        profile_code IN ('BASELOAD', 'PEAK', 'OFFPEAK', 'CUSTOM')
    ),
    FOREIGN KEY (contract_id) REFERENCES contracts(contract_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS volume_flexible_terms (
    contract_id TEXT PRIMARY KEY,
    minimum_quantity_mwh REAL NOT NULL CHECK (minimum_quantity_mwh > 0),
    maximum_quantity_mwh REAL NOT NULL,
    nomination_frequency TEXT NOT NULL CHECK (
        nomination_frequency IN ('DAILY', 'WEEKLY', 'MONTHLY')
    ),
    nomination_notice_days INTEGER NOT NULL CHECK (nomination_notice_days >= 0),
    swing_limit_mwh REAL NOT NULL CHECK (swing_limit_mwh >= 0),
    CHECK (maximum_quantity_mwh >= minimum_quantity_mwh),
    FOREIGN KEY (contract_id) REFERENCES contracts(contract_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS take_or_pay_terms (
    contract_id TEXT PRIMARY KEY,
    minimum_take_quantity_mwh REAL NOT NULL
        CHECK (minimum_take_quantity_mwh > 0),
    take_or_pay_fraction REAL NOT NULL
        CHECK (take_or_pay_fraction BETWEEN 0 AND 1),
    shortfall_price_eur_mwh REAL NOT NULL CHECK (shortfall_price_eur_mwh >= 0),
    make_up_allowed INTEGER NOT NULL CHECK (make_up_allowed IN (0, 1)),
    make_up_period_months INTEGER,
    CHECK (
        (make_up_allowed = 1 AND make_up_period_months > 0)
        OR (make_up_allowed = 0 AND make_up_period_months IS NULL)
    ),
    FOREIGN KEY (contract_id) REFERENCES contracts(contract_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS location_basis_terms (
    contract_id TEXT PRIMARY KEY,
    source_market_id TEXT NOT NULL,
    target_market_id TEXT NOT NULL,
    basis_spread_eur_mwh REAL NOT NULL,
    CHECK (source_market_id <> target_market_id),
    FOREIGN KEY (contract_id) REFERENCES contracts(contract_id) ON DELETE CASCADE,
    FOREIGN KEY (source_market_id) REFERENCES markets(market_id),
    FOREIGN KEY (target_market_id) REFERENCES markets(market_id)
);

CREATE TABLE IF NOT EXISTS contract_delivery_periods (
    contract_id TEXT NOT NULL,
    delivery_month TEXT NOT NULL,
    quantity_mwh REAL NOT NULL CHECK (quantity_mwh > 0),
    period_status TEXT NOT NULL CHECK (
        period_status IN ('PLANNED', 'DELIVERED', 'CANCELLED')
    ),
    PRIMARY KEY (contract_id, delivery_month),
    FOREIGN KEY (contract_id) REFERENCES contracts(contract_id) ON DELETE CASCADE,
    FOREIGN KEY (delivery_month) REFERENCES delivery_months(delivery_month)
);

CREATE TABLE IF NOT EXISTS contract_delivery_shape_weights (
    contract_id TEXT NOT NULL,
    delivery_month TEXT NOT NULL,
    profile_block TEXT NOT NULL CHECK (
        profile_block IN ('BASELOAD', 'PEAK', 'OFFPEAK')
    ),
    volume_weight REAL NOT NULL CHECK (volume_weight BETWEEN 0 AND 1),
    PRIMARY KEY (contract_id, delivery_month, profile_block),
    FOREIGN KEY (contract_id, delivery_month)
        REFERENCES contract_delivery_periods(contract_id, delivery_month)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS contract_settlement_periods (
    contract_id TEXT NOT NULL,
    delivery_month TEXT NOT NULL,
    settlement_due_date TEXT NOT NULL,
    settlement_status TEXT NOT NULL CHECK (
        settlement_status IN ('PENDING', 'SETTLED', 'CANCELLED')
    ),
    PRIMARY KEY (contract_id, delivery_month),
    FOREIGN KEY (contract_id, delivery_month)
        REFERENCES contract_delivery_periods(contract_id, delivery_month)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS contract_control_exceptions (
    exception_id TEXT PRIMARY KEY,
    contract_id TEXT NOT NULL,
    inclusion_scope TEXT NOT NULL CHECK (
        inclusion_scope IN ('RISK', 'VALUATION')
    ),
    blocking_flag INTEGER NOT NULL CHECK (blocking_flag = 1),
    reason TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    UNIQUE (contract_id, inclusion_scope),
    FOREIGN KEY (contract_id) REFERENCES contracts(contract_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS contract_dimension_targets (
    dimension_name TEXT NOT NULL CHECK (
        dimension_name IN (
            'CONTRACT_TOTAL',
            'CONTRACT_TYPE',
            'CONTRACT_STATUS',
            'DELIVERY_STATUS',
            'OPEN_DELIVERY_STATUS',
            'OPEN_MATURITY_BUCKET',
            'BOOK',
            'MARKET',
            'COMMODITY',
            'DIRECTION',
            'COUNTERPARTY_CATEGORY',
            'PORTFOLIO'
        )
    ),
    dimension_value TEXT NOT NULL,
    expected_count INTEGER NOT NULL CHECK (expected_count > 0),
    PRIMARY KEY (dimension_name, dimension_value)
);

CREATE INDEX IF NOT EXISTS idx_contracts_portfolio_book
    ON contracts(portfolio_id, book_id);
CREATE INDEX IF NOT EXISTS idx_contracts_status_delivery
    ON contracts(contract_status, delivery_status);
CREATE INDEX IF NOT EXISTS idx_contracts_market_direction
    ON contracts(market_id, direction);
CREATE INDEX IF NOT EXISTS idx_contracts_counterparty
    ON contracts(counterparty_id);
CREATE INDEX IF NOT EXISTS idx_contracts_maturity
    ON contracts(maturity_bucket);
CREATE INDEX IF NOT EXISTS idx_contract_delivery_month
    ON contract_delivery_periods(delivery_month);

CREATE TRIGGER IF NOT EXISTS trg_open_contract_insert_inclusion
BEFORE INSERT ON contracts
WHEN NEW.contract_status = 'OPEN'
    AND (
        NEW.risk_inclusion_flag <> 1
        OR NEW.valuation_inclusion_flag <> 1
    )
BEGIN
    SELECT RAISE(
        ABORT,
        'OPEN contracts must be included unless a blocking exception is recorded'
    );
END;

CREATE TRIGGER IF NOT EXISTS trg_open_contract_update_inclusion
BEFORE UPDATE OF
    contract_status,
    risk_inclusion_flag,
    valuation_inclusion_flag
ON contracts
WHEN NEW.contract_status = 'OPEN'
BEGIN
    SELECT CASE
        WHEN NEW.risk_inclusion_flag = 0
            AND NOT EXISTS (
                SELECT 1
                FROM contract_control_exceptions
                WHERE contract_id = NEW.contract_id
                    AND inclusion_scope = 'RISK'
                    AND blocking_flag = 1
            )
        THEN RAISE(ABORT, 'OPEN risk exclusion requires a blocking exception')
    END;
    SELECT CASE
        WHEN NEW.valuation_inclusion_flag = 0
            AND NOT EXISTS (
                SELECT 1
                FROM contract_control_exceptions
                WHERE contract_id = NEW.contract_id
                    AND inclusion_scope = 'VALUATION'
                    AND blocking_flag = 1
            )
        THEN RAISE(ABORT, 'OPEN valuation exclusion requires a blocking exception')
    END;
END;

CREATE TRIGGER IF NOT EXISTS trg_open_contract_exception_insert
BEFORE INSERT ON contract_control_exceptions
WHEN NOT EXISTS (
    SELECT 1 FROM contracts
    WHERE contract_id = NEW.contract_id AND contract_status = 'OPEN'
)
BEGIN
    SELECT RAISE(ABORT, 'Inclusion exceptions apply only to OPEN contracts');
END;

CREATE TRIGGER IF NOT EXISTS trg_open_contract_exception_delete
BEFORE DELETE ON contract_control_exceptions
WHEN EXISTS (
    SELECT 1
    FROM contracts
    WHERE contract_id = OLD.contract_id
        AND contract_status = 'OPEN'
        AND (
            (OLD.inclusion_scope = 'RISK' AND risk_inclusion_flag = 0)
            OR (OLD.inclusion_scope = 'VALUATION' AND valuation_inclusion_flag = 0)
        )
)
BEGIN
    SELECT RAISE(
        ABORT,
        'Cannot remove a blocking exception while its inclusion flag is false'
    );
END;

CREATE TRIGGER IF NOT EXISTS trg_location_basis_market_commodity
BEFORE INSERT ON location_basis_terms
WHEN NOT EXISTS (
    SELECT 1
    FROM markets AS source
    JOIN markets AS target
        ON target.market_id = NEW.target_market_id
    JOIN contracts AS contract
        ON contract.contract_id = NEW.contract_id
    WHERE source.market_id = NEW.source_market_id
        AND source.market_id = contract.market_id
        AND source.commodity = target.commodity
        AND source.market_id <> target.market_id
)
BEGIN
    SELECT RAISE(
        ABORT,
        'Location basis requires distinct source and target markets of one commodity'
    );
END;

INSERT OR IGNORE INTO portfolios (
    portfolio_id, portfolio_name, reporting_currency
) VALUES (
    'PORT-SYN-CHF-001', 'Synthetic CHF Portfolio', 'CHF'
);

INSERT OR IGNORE INTO books (
    book_id, portfolio_id, book_name, expected_contract_count
) VALUES
    ('BOOK-STRATEGIC-FORWARD', 'PORT-SYN-CHF-001',
        'Strategic Forward Book', 300),
    ('BOOK-TACTICAL-TRADING', 'PORT-SYN-CHF-001',
        'Tactical Trading Book', 200),
    ('BOOK-STRUCTURED-OPTIONALITY', 'PORT-SYN-CHF-001',
        'Structured & Optionality Book', 250),
    ('BOOK-BASIS-CROSS-MARKET', 'PORT-SYN-CHF-001',
        'Basis & Cross-Market Book', 150),
    ('BOOK-HEDGE', 'PORT-SYN-CHF-001', 'Hedge Book', 100);

INSERT OR IGNORE INTO counterparties (
    counterparty_id, counterparty_name, counterparty_category, is_synthetic
) VALUES
    ('CP-UTL-01', 'Synthetic Utility 01', 'UTILITY', 1),
    ('CP-UTL-02', 'Synthetic Utility 02', 'UTILITY', 1),
    ('CP-UTL-03', 'Synthetic Utility 03', 'UTILITY', 1),
    ('CP-UTL-04', 'Synthetic Utility 04', 'UTILITY', 1),
    ('CP-UTL-05', 'Synthetic Utility 05', 'UTILITY', 1),
    ('CP-PRD-01', 'Synthetic Producer 01', 'PRODUCER', 1),
    ('CP-PRD-02', 'Synthetic Producer 02', 'PRODUCER', 1),
    ('CP-PRD-03', 'Synthetic Producer 03', 'PRODUCER', 1),
    ('CP-PRD-04', 'Synthetic Producer 04', 'PRODUCER', 1),
    ('CP-PRD-05', 'Synthetic Producer 05', 'PRODUCER', 1),
    ('CP-IND-01', 'Synthetic Industrial 01', 'INDUSTRIAL', 1),
    ('CP-IND-02', 'Synthetic Industrial 02', 'INDUSTRIAL', 1),
    ('CP-IND-03', 'Synthetic Industrial 03', 'INDUSTRIAL', 1),
    ('CP-IND-04', 'Synthetic Industrial 04', 'INDUSTRIAL', 1),
    ('CP-IND-05', 'Synthetic Industrial 05', 'INDUSTRIAL', 1),
    ('CP-TRD-01', 'Synthetic Trading House 01', 'TRADING_HOUSE', 1),
    ('CP-TRD-02', 'Synthetic Trading House 02', 'TRADING_HOUSE', 1),
    ('CP-TRD-03', 'Synthetic Trading House 03', 'TRADING_HOUSE', 1),
    ('CP-TRD-04', 'Synthetic Trading House 04', 'TRADING_HOUSE', 1),
    ('CP-TRD-05', 'Synthetic Trading House 05', 'TRADING_HOUSE', 1),
    ('CP-FIN-01', 'Synthetic Financial 01', 'FINANCIAL', 1),
    ('CP-FIN-02', 'Synthetic Financial 02', 'FINANCIAL', 1),
    ('CP-FIN-03', 'Synthetic Financial 03', 'FINANCIAL', 1),
    ('CP-FIN-04', 'Synthetic Financial 04', 'FINANCIAL', 1),
    ('CP-FIN-05', 'Synthetic Financial 05', 'FINANCIAL', 1);

INSERT OR IGNORE INTO contract_dimension_targets (
    dimension_name, dimension_value, expected_count
) VALUES
    ('CONTRACT_TOTAL', 'ALL', 1000),
    ('CONTRACT_TYPE', 'FIXED_PRICE_FORWARD', 250),
    ('CONTRACT_TYPE', 'FLOATING_PRICE', 140),
    ('CONTRACT_TYPE', 'COMMODITY_SWAP', 160),
    ('CONTRACT_TYPE', 'EUROPEAN_CALL', 90),
    ('CONTRACT_TYPE', 'EUROPEAN_PUT', 70),
    ('CONTRACT_TYPE', 'SHAPED', 100),
    ('CONTRACT_TYPE', 'VOLUME_FLEXIBLE', 70),
    ('CONTRACT_TYPE', 'TAKE_OR_PAY', 70),
    ('CONTRACT_TYPE', 'LOCATION_BASIS', 50),
    ('CONTRACT_STATUS', 'OPEN', 800),
    ('CONTRACT_STATUS', 'SETTLED', 120),
    ('CONTRACT_STATUS', 'EXPIRED', 50),
    ('CONTRACT_STATUS', 'TERMINATED', 30),
    ('DELIVERY_STATUS', 'PRE_DELIVERY', 500),
    ('DELIVERY_STATUS', 'IN_DELIVERY', 300),
    ('DELIVERY_STATUS', 'COMPLETED', 170),
    ('DELIVERY_STATUS', 'NOT_APPLICABLE', 30),
    ('OPEN_DELIVERY_STATUS', 'PRE_DELIVERY', 500),
    ('OPEN_DELIVERY_STATUS', 'IN_DELIVERY', 300),
    ('OPEN_MATURITY_BUCKET', '0-3_MONTHS', 280),
    ('OPEN_MATURITY_BUCKET', '4-12_MONTHS', 320),
    ('OPEN_MATURITY_BUCKET', '13-24_MONTHS', 200),
    ('BOOK', 'BOOK-STRATEGIC-FORWARD', 300),
    ('BOOK', 'BOOK-TACTICAL-TRADING', 200),
    ('BOOK', 'BOOK-STRUCTURED-OPTIONALITY', 250),
    ('BOOK', 'BOOK-BASIS-CROSS-MARKET', 150),
    ('BOOK', 'BOOK-HEDGE', 100),
    ('MARKET', 'APN', 275),
    ('MARKET', 'APS', 275),
    ('MARKET', 'HGG', 225),
    ('MARKET', 'AGH', 225),
    ('COMMODITY', 'POWER', 550),
    ('COMMODITY', 'GAS', 450),
    ('DIRECTION', 'BUY', 550),
    ('DIRECTION', 'SELL', 450),
    ('COUNTERPARTY_CATEGORY', 'UTILITY', 5),
    ('COUNTERPARTY_CATEGORY', 'PRODUCER', 5),
    ('COUNTERPARTY_CATEGORY', 'INDUSTRIAL', 5),
    ('COUNTERPARTY_CATEGORY', 'TRADING_HOUSE', 5),
    ('COUNTERPARTY_CATEGORY', 'FINANCIAL', 5),
    ('PORTFOLIO', 'PORT-SYN-CHF-001', 1);

CREATE VIEW IF NOT EXISTS stage3_reconciliation AS
WITH actual_counts (dimension_name, dimension_value, actual_count) AS (
    SELECT 'CONTRACT_TOTAL', 'ALL', COUNT(*) FROM contracts
    UNION ALL
    SELECT 'CONTRACT_TYPE', contract_type, COUNT(*)
    FROM contracts GROUP BY contract_type
    UNION ALL
    SELECT 'CONTRACT_STATUS', contract_status, COUNT(*)
    FROM contracts GROUP BY contract_status
    UNION ALL
    SELECT 'DELIVERY_STATUS', delivery_status, COUNT(*)
    FROM contracts GROUP BY delivery_status
    UNION ALL
    SELECT 'OPEN_DELIVERY_STATUS', delivery_status, COUNT(*)
    FROM contracts
    WHERE contract_status = 'OPEN'
    GROUP BY delivery_status
    UNION ALL
    SELECT 'OPEN_MATURITY_BUCKET', maturity_bucket, COUNT(*)
    FROM contracts
    WHERE contract_status = 'OPEN'
    GROUP BY maturity_bucket
    UNION ALL
    SELECT 'BOOK', book_id, COUNT(*) FROM contracts GROUP BY book_id
    UNION ALL
    SELECT 'MARKET', market_id, COUNT(*) FROM contracts GROUP BY market_id
    UNION ALL
    SELECT 'COMMODITY', markets.commodity, COUNT(*)
    FROM contracts JOIN markets USING (market_id)
    GROUP BY markets.commodity
    UNION ALL
    SELECT 'DIRECTION', direction, COUNT(*) FROM contracts GROUP BY direction
    UNION ALL
    SELECT 'COUNTERPARTY_CATEGORY', counterparty_category, COUNT(*)
    FROM counterparties GROUP BY counterparty_category
    UNION ALL
    SELECT 'PORTFOLIO', portfolio_id, COUNT(*)
    FROM portfolios GROUP BY portfolio_id
)
SELECT
    targets.dimension_name,
    targets.dimension_value,
    targets.expected_count,
    COALESCE(actual_counts.actual_count, 0) AS actual_count,
    CASE
        WHEN targets.expected_count = COALESCE(actual_counts.actual_count, 0)
        THEN 1 ELSE 0
    END AS is_reconciled
FROM contract_dimension_targets AS targets
LEFT JOIN actual_counts
    ON actual_counts.dimension_name = targets.dimension_name
    AND actual_counts.dimension_value = targets.dimension_value;
