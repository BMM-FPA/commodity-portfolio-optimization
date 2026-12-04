CREATE VIEW IF NOT EXISTS fx_rates_chf_per_eur AS
SELECT
    fx_date,
    currency_pair,
    quote_convention,
    rate_chf_per_eur,
    rate_type,
    generator_version,
    seed_id
FROM fx_rates;

CREATE VIEW IF NOT EXISTS spot_prices_chf AS
SELECT
    s.price_date,
    s.market_id,
    s.spot_price_eur_mwh,
    s.settlement_price_eur_mwh,
    f.rate_chf_per_eur,
    s.spot_price_eur_mwh * f.rate_chf_per_eur AS spot_price_chf_mwh,
    s.settlement_price_eur_mwh * f.rate_chf_per_eur AS settlement_price_chf_mwh,
    s.price_status,
    s.generator_version,
    s.seed_id
FROM spot_prices AS s
JOIN fx_rates AS f ON f.fx_date = s.price_date;

CREATE VIEW IF NOT EXISTS forward_curves_chf AS
SELECT
    c.valuation_date,
    c.market_id,
    c.delivery_month,
    c.curve_rank,
    c.forward_price_eur_mwh,
    f.rate_chf_per_eur,
    c.forward_price_eur_mwh * f.rate_chf_per_eur AS forward_price_chf_mwh,
    c.curve_method,
    c.generator_version,
    c.seed_id
FROM forward_curves AS c
JOIN fx_rates AS f ON f.fx_date = c.valuation_date;
