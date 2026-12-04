PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS run_manifest (
    run_id TEXT PRIMARY KEY,
    stage TEXT NOT NULL,
    generator_version TEXT NOT NULL,
    configuration_version TEXT NOT NULL,
    calendar_seed INTEGER,
    fx_seed INTEGER,
    spot_seed INTEGER,
    forward_curve_seed INTEGER,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    run_status TEXT NOT NULL CHECK (run_status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    failure_message TEXT,
    generated_record_counts TEXT
);

CREATE TABLE IF NOT EXISTS validation_results (
    validation_result_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    dataset_name TEXT NOT NULL,
    check_name TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('INFO', 'WARNING', 'BLOCKING')),
    expected_value TEXT,
    observed_value TEXT,
    status TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL', 'WARN')),
    exception_message TEXT,
    checked_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES run_manifest(run_id)
);

CREATE TABLE IF NOT EXISTS markets (
    market_id TEXT PRIMARY KEY,
    commodity TEXT NOT NULL CHECK (commodity IN ('POWER', 'GAS')),
    market_name TEXT NOT NULL,
    price_currency TEXT NOT NULL CHECK (price_currency = 'EUR'),
    price_unit TEXT NOT NULL CHECK (price_unit = 'EUR/MWh'),
    is_synthetic INTEGER NOT NULL CHECK (is_synthetic IN (0, 1))
);

CREATE TABLE IF NOT EXISTS calendar (
    calendar_date TEXT PRIMARY KEY,
    year INTEGER NOT NULL,
    month INTEGER NOT NULL,
    day INTEGER NOT NULL,
    day_of_week INTEGER NOT NULL CHECK (day_of_week BETWEEN 1 AND 7),
    is_weekday INTEGER NOT NULL CHECK (is_weekday IN (0, 1)),
    is_business_day INTEGER NOT NULL CHECK (is_business_day IN (0, 1)),
    calendar_version TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS delivery_months (
    delivery_month TEXT PRIMARY KEY,
    delivery_year INTEGER NOT NULL,
    delivery_month_number INTEGER NOT NULL CHECK (delivery_month_number BETWEEN 1 AND 12),
    delivery_start_date TEXT NOT NULL,
    delivery_end_date TEXT NOT NULL,
    calendar_days INTEGER NOT NULL CHECK (calendar_days > 0)
);

CREATE TABLE IF NOT EXISTS fx_rates (
    fx_date TEXT PRIMARY KEY,
    currency_pair TEXT NOT NULL CHECK (currency_pair = 'EUR/CHF'),
    quote_convention TEXT NOT NULL CHECK (quote_convention = 'CHF_PER_EUR'),
    rate_chf_per_eur REAL NOT NULL CHECK (rate_chf_per_eur > 0),
    rate_type TEXT NOT NULL,
    generator_version TEXT NOT NULL,
    seed_id INTEGER NOT NULL,
    FOREIGN KEY (fx_date) REFERENCES calendar(calendar_date)
);

CREATE TABLE IF NOT EXISTS spot_prices (
    price_date TEXT NOT NULL,
    market_id TEXT NOT NULL,
    spot_price_eur_mwh REAL NOT NULL CHECK (spot_price_eur_mwh > 0),
    settlement_price_eur_mwh REAL NOT NULL CHECK (settlement_price_eur_mwh > 0),
    price_status TEXT NOT NULL,
    generator_version TEXT NOT NULL,
    seed_id INTEGER NOT NULL,
    PRIMARY KEY (price_date, market_id),
    FOREIGN KEY (price_date) REFERENCES calendar(calendar_date),
    FOREIGN KEY (market_id) REFERENCES markets(market_id)
);

CREATE TABLE IF NOT EXISTS forward_curves (
    valuation_date TEXT NOT NOT NULL,
    market_id TEXT NOT NULL,
    delivery_month TEXT NOT NULL,
    forward_price_eur_mwh REAL NOT NULL CHECK (forward_price_eur_mwh > 0),
    curve_rank INTEGER NOT NULL CHECK (curve_rank BETWEEN 1 AND 24),
    curve_method TEXT NOT NULL,
    generator_version TEXT NOT NULL,
    seed_id INTEGER NOT NULL,
    PRIMARY KEY (valuation_date, market_id, delivery_month),
    FOREIGN KEY (valuation_date) REFERENCES calendar(calendar_date),
    FOREIGN KEY (market_id) REFERENCES markets(market_id),
    FOREIGN KEY (delivery_month) REFERENCES delivery_months(delivery_month)
);

CREATE INDEX IF NOT EXISTS idx_spot_market_date ON spot_prices(market_id, price_date);
CREATE INDEX IF NOT EXISTS idx_fx_date ON fx_rates(fx_date);
CREATE INDEX IF NOT EXISTS idx_curve_market_valuation ON forward_curves(market_id, valuation_date);
CREATE INDEX IF NOT EXISTS idx_validation_run ON validation_results(run_id);
