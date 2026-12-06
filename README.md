# commodity-portfolio-optimization
Quantitative power and gas portfolio analytics covering forward curves, valuation, market risk, stress testing and hedge optimisation using synthetic data.

## Stage Roadmap

Completed analytics releases include Stage 5A exposure persistence, Stage 5A.1
exposure generation, Stage 5B historical P&L replay, and Stage 5C historical
VaR and Expected Shortfall. Stage 5C.1 adds group-level risk coverage
classification without changing the historical VaR or Expected Shortfall
methods. Stage 5D adds parametric VaR and Expected Shortfall, Stage 5E adds
modelled volatility and covariance forecasts, and Stage 5F adds Monte Carlo
VaR and Expected Shortfall. Stage 5G adds deterministic synthetic stress
scenarios. Stage 5H adds historical replay attribution, and Stage 5I adds
coverage-aware position and limit monitoring. Stage 5J adds analytical direct
hedge optimisation. Later releases require separate approval.

Stage 3 generation supports exactly **2025-12-31**. Mid-month valuation is
outside the approved scope. Supporting an in-progress monthly delivery period
requires a separately approved delivered-versus-remaining quantity policy.

## Stage 5A exposure aggregation

Net and absolute gross MWh are derived from once-summed buy and sell quantities
to preserve the database's exact aggregate quantity invariants.

## Stage 6 generated input persistence

`populate_generated_inputs` in `commodity_analytics.orchestration_inputs`
persists Stage 2A calendar, delivery months, governed markets, FX, spot and
forward curves, followed by Stage 3 contracts, terms, delivery and settlement
periods, shape weights and hedge relationships. Stage 3 reference records are
already seeded by the schema. Market identifiers, names and commodities come
from the approved Stage 3 configuration and rules; the Stage 6 synthetic
workflow explicitly sets `is_synthetic=1`.

The caller supplies an existing database with migrations through 017, foreign
keys enabled, a RUNNING orchestration run and an active transaction. The
adapter neither creates a database nor applies migrations. It uses a savepoint
to roll back both stages' generated rows and successful controls on failure;
failure and blocked-step evidence remains in the caller's transaction. On
success or failure the transaction remains open: the caller must commit to
retain the results or failure evidence, or roll back to discard them.

Configuration files are recorded as UTF-8 snapshots with SHA-256 of their exact
bytes; individual seed values and generator identities are recorded from the
loaded configurations. Dataset fingerprints use SHA-256 over newline-delimited
compact ASCII JSON arrays in explicit primary-key order and explicit column
order. Finite floats are encoded as tagged `float.hex()` values, preserving
their binary values. Generated and persisted counts and fingerprints, Stage 3
allocations and native reconciliation, and foreign keys are controlled. This
adapter does not execute analytical stages.

The Stage 6 runner `python -m commodity_analytics.orchestration` creates
an exclusively new database, applies the exact migrations 001-017, records their
SHA-256 evidence and environment, initialises the full step graph, and populates
the Stage 2A and Stage 3 inputs. Pass `--database`, `--run-id`,
`--monitoring-cutoff-utc`, `--stage2a-config`, `--stage3-config` and
`--seed-config`; `--migration-directory` is optional. By default only migration
and input steps execute. Add `--through-stage5d` to execute valuation preflight,
valuation, exposure, historical replay, historical risk and group coverage, and
parametric risk; `--configuration-directory` optionally selects the directory
containing the Stage 4-5D configuration files. Later steps remain pending and
the overall run remains RUNNING, not a completed pipeline.

Preflight has a distinct native identity, valuation through historical risk
share a base identity, and parametric risk has an independent identity.
Preflight scope and input provenance are recorded separately from Stage 4.2
inputs. Generated sources, configuration files and native outputs are
fingerprinted and checked around execution, together with native controls,
reconciliation views and foreign keys. Native output fingerprints use the same
ordered serialization described above; timestamps in native output rows are
included for within-run integrity, not cross-run reproducibility. Partial
coverage remains partial: unsupported and excluded contracts are not reported
as fully covered. A failed stage retains available native evidence, marks
dependent steps blocked, and terminalises the orchestration run last.

The runner owns and commits its database transactions. A failed initialization
leaves the incomplete database for inspection; it must never be retried in
place. After the evidence schema is initialized, controlled failures retain
diagnostics and blocked steps before the run is marked FAILED. Each retry
requires both a new database path and a new run ID. Run-ID uniqueness is
enforced within each SQLite database only; uniqueness across databases is the
caller's governance responsibility, with no external registry.

## Stage 5J analytical hedge optimisation

Stage 5J proposes synthetic direct monthly fixed-forward hedges for the
supported valued portfolio population. It minimises 99% CHF historical
replay Expected Shortfall using the Stage 5C fractional-tail method. It does
not create orders, execute trades, hedge unsupported risk, or calculate
post-hedge parametric risk, Monte Carlo risk, stress or limit compliance.
Partial outputs are labelled `MEASURED_SUBSET_ONLY`. Known unsupported
physical quantities remain in physical position bounds, separately from
measured-risk positions.

Apply migrations through `016_hedge_optimisation.sql`, enable SQLite foreign
keys, and use a connection without an active transaction. Load
`config/stage5j.toml` using `load_stage5j_config` and call
`run_hedge_optimisation` with an independent run ID, a successful Stage 5D
run ID, an explicit UTC monitoring cutoff, and paths to the externally
approved synthetic universe and mandate. No production instruments, prices,
costs, bounds or approvals are supplied. Solver version `highspy==1.10.0`
and effective HiGHS settings are recorded; numerical reproducibility is
within tolerance on the same recorded environment.

The UTF-8 JSON universe root contains `schema_version`
(`stage5j-universe-1.0`), `universe_id`, integer `version`, `portfolio_id`,
`effective_date`, `expiry_date`, `approval` and `instruments`. The approval
object contains `owner`, `approver`, `approved_at` and `approval_reference`.
Each instrument contains `instrument_id`, integer `version`, `status`,
`instrument_type`, `hedge_type`, `market_id`, `commodity`, `delivery_month`,
`execution_book_id`, `quantity_unit`, `price_currency`, `price_unit`,
`pricing_method`, `buy_cap_mwh`, `sell_cap_mwh`, `post_position_min_mwh`,
`post_position_max_mwh` and `transaction_cost_eur_per_mwh`. Prices are the
existing valuation-date EUR forward curves, not executable prices.

The mandate root contains `schema_version` (`stage5j-mandate-1.0`),
`mandate_id`, integer `version`, `portfolio_id`, `valuation_date`,
`effective_date`, `expiry_date`, the same `approval` object,
`aggregation_level`, `aggregation_key`, `hedge_type`, `objective`,
`allow_measured_subset`, `aggregate_trade_cap_mwh`,
`transaction_cost_budget_chf` (nullable), `universe_id` and `universe_version`.
Monetary and quantity values are canonical decimal strings. The mandate
selects a portfolio and permits only direct hedges; the execution book is an
analytical allocation label, not a trading authorisation. Approval references
are supplied evidence, not cryptographic verification.
The cutoff does not prove intraday availability of upstream market inputs.

Successful runs retain 42 input snapshots, 16 controls, a solver run and one
solver step per lexicographic optimisation, portfolio coverage, physical
positions, direct recommendations, 782 scenario rows, 97 factor rows and four
historical-risk rows. Controlled failures retain input, control, issue and
solver evidence, but no normal recommendations or post-hedge outputs.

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

## Stage 5G deterministic stress scenarios

Stage 5G applies eight immutable, synthetic analytical scenarios to the
successful Stage 5D factor sensitivities. The catalog contains parallel,
market-specific, rank-specific, seasonal, EUR/CHF, and combined shocks. Each
scenario persists all 97 ordered simple-return shocks; the seasonal profile
uses valuation-date delivery months rather than inferring season from curve
rank. These severities are educational assumptions, not forecasts or calibrated
market stresses.

Commodity P&L is calculated from EUR/MWh factor sensitivities. CHF P&L uses
the `CHF_PER_EUR` quote and includes the exact commodity/FX interaction term.
Results retain Stage 5C.1 coverage: unsupported-active amounts remain NULL,
partial groups cover only supported contracts, and inactive groups report zero
only after sensitivity and P&L reconciliation. Stage 5G does not calculate
VaR/ES, change Stage 5D–5F results, or define limits or hedge recommendations.

Load `config/stage5g.toml` with `load_stage5g_config`, followed by the nine
Stage 5D/upstream configuration paths accepted by `load_stage5d_config`.
Apply SQL migrations through `013_stress_scenario_analysis.sql`, enable SQLite
foreign keys, and use a connection without an active transaction. Call
`run_stress_scenario_analysis` with a new stress-scenario run ID, a successful
Stage 5D run ID, and the validated configuration. Successful runs retain 36
provenance snapshots, eight scenario definitions, 776 factor shocks, 18
coverage groups, 288 EUR/CHF group results, 80 aggregation reconciliations, and
13 blocking controls. Failed runs retain provenance and controls but publish
no calculation outputs. Stage 5G is independent of Stage 5E/5F covariance
forecasts and later releases require separate approval.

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

## Stage 5H historical replay P&L attribution

Stage 5H decomposes the hypothetical Stage 5B one-day historical replay of the
fixed valuation-date portfolio into 96 commodity-factor contributions, the
EUR_CHF FX contribution, the explicit CHF commodity/FX interaction, and a
reconciliation residual. It preserves the Stage 5C.1 coverage classifications;
partial amounts represent only supported valued contracts, and
unsupported-active sensitivities, returns, and contribution amounts are NULL.
The results are not realized portfolio P&L and do not represent lifecycle-aware
or accounting attribution.

Load `config/stage5h_historical_replay_attribution.toml` with
`load_stage5h_config`, followed by the nine Stage 5D/upstream configuration
paths accepted by `load_stage5d_config`. Apply migrations through
`014_historical_replay_pnl_attribution.sql`, enable SQLite foreign keys, and
use a connection without an active transaction. Call
`run_historical_replay_pnl_attribution` with a new attribution run ID, a
successful Stage 5D run ID, and the validated configuration.

Successful runs retain 36 provenance snapshots, 18 coverage groups, 1,365,372
factor rows, 14,076 group/scenario component rows, 7,820 dimension/currency
reconciliations, and 14 blocking controls. Failed runs retain provenance and
controls but no normal attribution outputs; observed residual breaches remain
as immutable investigation evidence. There is no monthly P&L view because
monthly grouping of these scenarios would not represent a monthly portfolio
result. New-trade, lifecycle, volume-change, curve-roll, standalone basis, and
option attribution remain unsupported by the current valuation and
transaction-state inputs.

## Stage 5I position and risk-limit monitoring

Stage 5I evaluates explicitly approved external limits; no production limits
or thresholds are supplied by this repository. Physical MWh limits include
all applicable open, risk-included contracts with reconciled Stage 5A
quantities, including contracts unsupported by valuation. MTM, VaR/ES and
stress results retain their separate valuation and risk coverage. Partial
observations are measured-subset evidence, not full-portfolio passes or
confirmed breaches. Unsupported amounts and utilisation are NULL.

Apply migrations through `015_position_risk_limit_monitoring.sql`, enable
SQLite foreign keys, and use a connection without an active transaction. Load
`config/stage5i.toml` with `load_stage5i_config` and call
`run_limit_monitoring` with an independent run ID, the Stage 5A run ID,
explicit UTC monitoring cutoff, and paths to the approved obligation manifest
and limit catalogue. Historical, parametric, Monte Carlo and stress run IDs are
required only when selected obligations require their respective lineage.
Successful runs retain 65 provenance slots, selected family/group coverage,
one result per obligation, threshold observations and 15 controls. Controlled
failures retain the provenance and controls and any definition issues, but no
normal results. Stage 5F stability warnings remain visible.

Both external files are UTF-8 JSON. The manifest contains `schema_version`
(`stage5i-obligations-1.0`), `manifest_id`, integer `version`, an `approval`
object (`owner`, `approver`, `approved_at`, `approval_reference`), and a
non-empty `obligations` array. Each obligation has `obligation_id` and a
`selector`. The catalogue contains `schema_version` (`stage5i-catalogue-1.0`),
`catalogue_id`, integer `version`, and `definitions`. Each definition has
`limit_id`, integer `version`, `obligation_id`, the matching `selector`,
canonical decimal strings `limit_amount`, `warning_fraction` and
`critical_fraction`, `effective_date`, inclusive `expiry_date`, `status`
(`ACTIVE` or `INACTIVE`), and the four approval fields. Approval timestamps
must be UTC ISO timestamps ending in `Z`.

Every selector explicitly contains `portfolio_id`, `aggregation_level`,
`aggregation_key`, `metric`, `source_method`, `unit`, `currency`,
`confidence_bps`, `scenario_id`, `stress_catalog_version` and
`stress_catalog_fingerprint`; inapplicable fields must be JSON `null`. Metric
identifiers and compatibility rules are defined in `stage5i_config.py`.
Obligations and definitions are sorted by ID and JSON keys are sorted before
SHA-256 hashing. Actual limit amounts and thresholds require external governance.
Approval references are evidence supplied by the caller, not cryptographic
verification. Monitoring is point-in-time and may be retrospective; it does
not implement case management, trading actions or hedge optimisation.

