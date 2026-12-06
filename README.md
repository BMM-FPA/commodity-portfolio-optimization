# commodity-portfolio-optimization
Quantitative power and gas portfolio analytics covering forward curves, valuation, market risk, stress testing and hedge optimisation using synthetic data.

## Stage Roadmap

Completed analytics releases include Stage 5A exposure persistence, Stage 5A.1
exposure generation, Stage 5B historical P&L replay, and Stage 5C historical
VaR and Expected Shortfall. Stage 5C.1 adds group-level risk coverage
classification without changing the historical VaR or Expected Shortfall
methods. Stage 5D adds parametric VaR and Expected Shortfall, and Stage 5E
adds modelled volatility and covariance forecasts. Stage 5F and later releases
require separate approval.

## Stage 5D parametric risk

Stage 5D calculates one-day delta-normal VaR and Expected Shortfall for the
valued fixed-price-forward subset, in EUR and CHF at 95% and 99%. It uses the
782 paired Stage 5B scenarios, centred sample covariance, zero expected P&L,
and 96 commodity market/rank factors plus CHF-per-EUR FX. A separate
diagnostic reconciles exact CHF replay to linear P&L and commodity/FX
interaction; the interaction is not added to delta-normal risk.

`run_parametric_risk` in `commodity_analytics.parametric_risk` takes a new
parametric run ID, the four upstream run IDs, and a validated Stage 5D
configuration. Use a connection with foreign keys enabled and commit the
caller-owned transaction. Successful results retain Stage 5C.1 group coverage:
partial groups measure only supported contracts, and unsupported-active
groups report NULL risk rather than zero. A repeated successful execution
requires an explicit rerun version and reason. The methodology is educational
and uses synthetic data; later Stage 5 work is not included.

## Stage 5E volatility and covariance

`run_volatility_forecast` in `commodity_analytics.volatility_forecast` consumes
a successful Stage 5D run and its 782 paired Stage 5B scenarios. It computes
the normalized finite-window, zero-mean EWMA covariance of the same 96
commodity market/rank factors and CHF_PER_EUR FX factor, using the fixed
educational decay 0.94. This is not a calibrated optimum and differs from
Stage 5D's centred sample covariance. The forecast is for one business day
after the valuation-date close; no future calendar date or annualisation is
fabricated. Group outputs are linear EUR and CHF P&L volatilities, not VaR or
Expected Shortfall. Partial groups cover only supported forwards, and
unsupported-active group amounts are NULL.

## Stage 5F Monte Carlo risk

Stage 5F uses the successful Stage 5E one-business-day covariance forecast and
Stage 5D group sensitivities to estimate coverage-aware Monte Carlo VaR and
Expected Shortfall in EUR and CHF. The proposed educational policy uses 100,000
zero-mean multivariate-normal simulations, PCG64 seed 5,052,026, and the
existing 97-factor order. VaR is the nearest-rank loss; Expected Shortfall is
the mean of the largest exact empirical tail count at 95% and 99%.

The run persists its symmetric covariance square root, eigenvalue adjustment
evidence, source fingerprints, factor/P&L stream fingerprints, batch stability
diagnostics, and scenario-level aggregation controls. Unsupported-active group
amounts and diagnostics remain NULL; inactive groups report zero only after
sensitivity and P&L reconciliation. A stability warning is non-blocking and
does not imply model validation or forecast accuracy. Raw simulated scenarios
are not persisted.

Load `config/stage5f.toml` with `load_stage5f_config`, followed by the Stage 5E
configuration and its nine Stage 5D/upstream configuration paths. Apply SQL
migrations through `012_monte_carlo_var_es.sql`, enable SQLite foreign keys,
and use a connection without an active transaction. Stage 5F is independent
and does not change Stage 5D or Stage 5E stored results. It and later stages
remain subject to separate approval.

Load `config/stage5e.toml` with `load_stage5e_config`, providing the same nine
upstream configuration paths accepted by `load_stage5d_config`. Enable SQLite
foreign keys and use a connection without an active transaction. The forecast
acquires a write transaction and commits its successful results or controlled
failure evidence. A failed key can be retried with a new forecast ID; after
success, an intentional rerun requires the next rerun version and a reason.

The run snapshots 26 upstream datasets and all ten Stage 5D tables before
calculation. Upstream fingerprints are checked against Stage 5D provenance;
the ten Stage 5D fingerprints are checked again before commit and against
earlier successful forecasts of the same Stage 5D run. Stage 5D did not
fingerprint its own output tables, so the first Stage 5E snapshot cannot prove
every field was unchanged since Stage 5D completed. Independent checks
reconstruct the consumed factor mapping, sample covariance, sensitivities and
coverage. All outputs and baselines are synthetic and educational; no
forecast accuracy or unsupported-contract risk coverage is claimed.

