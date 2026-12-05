PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS valuation_runs (
    run_id TEXT PRIMARY KEY,
    portfolio_id TEXT NOT NULL,
    valuation_date TEXT NOT NULL,
    reporting_currency TEXT NOT NULL CHECK (reporting_currency = 'CHF'),
    configuration_version TEXT NOT NULL
        CHECK (length(trim(configuration_version)) > 0),
    FOREIGN KEY (run_id) REFERENCES run_manifest(run_id),
    FOREIGN KEY (portfolio_id) REFERENCES portfolios(portfolio_id),
    FOREIGN KEY (valuation_date) REFERENCES calendar(calendar_date)
);

CREATE TABLE IF NOT EXISTS valuation_run_inputs (
    run_id TEXT NOT NULL,
    dataset_name TEXT NOT NULL CHECK (
        dataset_name IN (
            'CONTRACTS',
            'FORWARD_CURVES',
            'SPOT_SETTLEMENT',
            'FX_RATES'
        )
    ),
    as_of_date TEXT,
    source_version TEXT NOT NULL CHECK (length(trim(source_version)) > 0),
    seed_id INTEGER CHECK (seed_id IS NULL OR seed_id >= 0),
    record_count INTEGER NOT NULL CHECK (record_count >= 0),
    content_fingerprint TEXT CHECK (
        content_fingerprint IS NULL OR length(trim(content_fingerprint)) > 0
    ),
    PRIMARY KEY (run_id, dataset_name),
    FOREIGN KEY (run_id) REFERENCES valuation_runs(run_id),
    FOREIGN KEY (as_of_date) REFERENCES calendar(calendar_date)
);

CREATE INDEX IF NOT EXISTS idx_valuation_runs_portfolio_date
    ON valuation_runs(portfolio_id, valuation_date);
CREATE INDEX IF NOT EXISTS idx_valuation_run_inputs_as_of_date
    ON valuation_run_inputs(dataset_name, as_of_date);

CREATE TRIGGER IF NOT EXISTS trg_valuation_run_manifest_consistency
BEFORE INSERT ON valuation_runs
WHEN NOT EXISTS (
    SELECT 1
    FROM run_manifest
    WHERE run_id = NEW.run_id
        AND stage = '4.1'
        AND configuration_version = NEW.configuration_version
)
BEGIN
    SELECT RAISE(
        ABORT,
        'Valuation run must match its Stage 4.1 run manifest'
    );
END;
