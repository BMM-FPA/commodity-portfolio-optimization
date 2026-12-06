# SQL storage conventions

Stage 2A uses SQLite as the reproducible local analytical store. The SQL is designed for MySQL portability later.

- Use the `sql/sqlite/` scripts for local setup.
- Keep foreign-key enforcement enabled on every SQLite connection.
- Preserve the run manifest and validation evidence for failed as well as successful runs.
- Store EUR source values in market tables and use CHF through reporting views.
- Store JSON or compact text in `generated_record_counts` for a portable audit representation.
- MySQL adaptation should convert `TEXT PRIMARY KEY` choices and `CHECK` support only when following the target MySQL version’s constraints.

## Execution order

1. `001_schema.sql`
2. `002_views.sql`
3. `003_stage3_schema.sql`
4. `004_valuation_foundation.sql`
5. `005_valuation_results.sql`
6. `006_exposure_foundation.sql`
7. `007_historical_pnl_replay.sql`
8. `008_historical_var_es.sql`
9. `009_historical_risk_group_coverage.sql`
10. `010_parametric_var_es.sql`
11. `011_volatility_covariance_forecast.sql`
12. `012_monte_carlo_var_es.sql`
13. `013_stress_scenario_analysis.sql`
14. `014_historical_replay_pnl_attribution.sql`
15. `015_position_risk_limit_monitoring.sql`
16. `016_hedge_optimisation.sql`
17. `017_orchestration.sql`

`003_stage3_schema.sql` adds the Stage 3.1 portfolio, book, counterparty, contract,
term, schedule, hedge, exception, and reconciliation schemas. It seeds only the
approved portfolio, five books, 25 synthetic counterparties, and reconciliation
targets. It does not create contract rows or generate a portfolio.

Stage 3.1 keeps contract status (`OPEN`, `SETTLED`, `EXPIRED`, `TERMINATED`)
separate from delivery status (`PRE_DELIVERY`, `IN_DELIVERY`, `COMPLETED`,
`NOT_APPLICABLE`). Its reconciliation view reports approved target counts against
current records; contract allocation targets will not reconcile until a later
generation stage populates contracts.

`004_valuation_foundation.sql` adds the Stage 4.1 run and input-provenance
structures. A valuation run is linked to its run manifest, portfolio, and
valuation date; each run can record one input snapshot per supported dataset.
Input metadata is constrained and indexed for traceability. This migration
does not create valuation result tables or perform valuation calculations.

`005_valuation_results.sql` adds the Stage 4.2 run summary, contract outcome,
and delivery-component persistence structures, plus
`valuation_run_reconciliation` for run-level outcome-count and valued-component
presence checks. It replaces the Stage 4.1-only run-manifest trigger with a
Stage 4.2 manifest/configuration check. Result tables enforce run, contract,
delivery, curve, and FX references; non-valued outcomes cannot store numeric
amounts. The schema stores supplied result fields only and performs no valuation
calculation.

`006_exposure_foundation.sql` adds the Stage 5A exposure summary, contract
exposures, aggregations, and control-result structures. It links exposure
outcomes to Stage 4.2 contract results and provides a run reconciliation view.
The migration itself stores supplied fields only; Stage 5A.1's exposure engine
populates these structures from reconciled Stage 4.2 results and delivery
schedules.

`007_historical_pnl_replay.sql` adds Stage 5B run/input provenance, historical
scenario, contract P&L, aggregation, and control-result structures, plus
`pnl_run_reconciliation`. P&L rows link to both Stage 4.2 valuation results and
Stage 5A contract exposures. The migration stores supplied replay results only;
it performs no P&L calculation.

`008_historical_var_es.sql` adds Stage 5C historical VaR and Expected Shortfall
run summaries, Stage 5B input fingerprints, metrics by aggregation group,
currency and confidence level, control evidence, and
`historical_risk_run_reconciliation`. It stores supplied risk results only and
does not generate scenarios or P&L.

`009_historical_risk_group_coverage.sql` adds group-level Stage 5C coverage
classification, a coverage reconciliation view, and the coverage-aware
`historical_var_es_reporting` view. It preserves the existing Stage 5C result
tables and rows. Consumers should use the reporting view so unsupported active
groups are represented as not measured, rather than as zero risk.

`010_parametric_var_es.sql` adds independently identified Stage 5D runs,
upstream lineage, source fingerprints, factor covariance, coverage snapshots,
sensitivities, parametric risk, interaction diagnostics and control evidence.
Use `parametric_var_es_reporting` for successful coverage-aware results and
`parametric_risk_run_reconciliation` for run counts and control status.

`011_volatility_covariance_forecast.sql` adds independent Stage 5E run lineage,
36 input fingerprints, EWMA weights, factor volatilities and covariance,
coverage snapshots, EUR/CHF group volatilities and control evidence. The
factor, covariance and group reporting views expose successful forecasts and
snapshot the Stage 5D sample baselines. Unsupported-active group amounts stay
NULL; `volatility_forecast_run_reconciliation` reports counts and control
status. Stage 5D results are not updated.

`012_monte_carlo_var_es.sql` adds independent Stage 5F run lineage, 44
provenance snapshots, the symmetric covariance square root and eigenvalue
evidence, coverage-aware EUR/CHF Monte Carlo VaR and Expected Shortfall,
ten-batch stability diagnostics, P&L aggregation reconciliation, and blocking
control evidence. Use `monte_carlo_var_es_reporting`,
`monte_carlo_group_reporting`, `monte_carlo_diagnostics_reporting`,
`monte_carlo_factor_loading_reporting`, and
`monte_carlo_risk_run_reconciliation`. Unsupported-active amounts remain
NULL; failed runs retain provenance and controls but no risk outputs. Stage 5D
and Stage 5E results are not updated.

`013_stress_scenario_analysis.sql` adds independent Stage 5G run lineage,
36 provenance snapshots, an immutable eight-scenario synthetic catalog and
97-factor shock vectors, Stage 5C.1 coverage snapshots, EUR/CHF stressed P&L,
commodity/FX interaction evidence, aggregation reconciliation, and blocking
controls. Use `stress_scenario_pnl_reporting`,
`stress_scenario_factor_shock_reporting`,
`stress_scenario_coverage_reporting`,
`stress_scenario_aggregation_reporting`, and
`stress_scenario_run_reconciliation`. Unsupported-active amounts remain NULL;
failed runs retain provenance and controls but no scenario outputs. Stage 5D,
Stage 5E, and Stage 5F persisted results are not updated.

`014_historical_replay_pnl_attribution.sql` adds independent Stage 5H
historical replay P&L attribution lineage, 36 provenance snapshots,
Stage 5C.1 coverage snapshots, ordered 97-factor EUR/CHF contributions,
group-level commodity/FX/interaction/residual components, dimension
reconciliation, residual-investigation evidence, and blocking controls. Use
the `historical_replay_pnl_attribution_*_reporting` views and
`historical_replay_pnl_attribution_run_reconciliation`. Outputs describe
hypothetical one-day replay of the fixed valuation-date portfolio, not
realized portfolio P&L. Unsupported-active amounts remain NULL; failed runs
retain provenance, controls, and any observed residual investigation evidence
but no normal attribution outputs. No monthly P&L view is provided.

`015_position_risk_limit_monitoring.sql` adds independent Stage 5I run
lineage, a fixed 65-slot provenance grid, governed obligation and definition
snapshots, metric-family coverage, results, immutable threshold observations,
definition issues and controls. The `limit_monitoring_*_reporting` views
preserve partial and unsupported coverage; `limit_monitoring_run_reconciliation`
shows successful and failed counts. No production thresholds or breach
management workflow are supplied.

`016_hedge_optimisation.sql` adds Stage 5J run identity, 42 provenance slots,
governed synthetic direct-instrument snapshots, separate physical and
measured-risk positions, solver evidence, scenario P&L, factor exposures,
historical VaR/ES and reconciliation controls. The `hedge_optimisation_*`
views expose successful coverage-labelled results. Failed runs retain
evidence but no normal output. No executable orders or downstream risk or
limit assessments are generated.

`017_orchestration.sql` adds Stage 6 evidence metadata for orchestration runs,
steps and their explicit dependencies, inputs, and controls. Dependencies must
refer to steps in the same run and precede the dependent step. A running run
can accumulate evidence; once it is successful or failed, the run and its
evidence cannot be inserted, updated or deleted. Failed and blocked steps retain
diagnostics. This migration adds metadata only and does not change calculation
results; it does not implement a runner.

The Stage 6 Step 3 runner creates a new database exclusively, validates and
applies migrations 001-017 in order, and records the exact migration bytes'
SHA-256 fingerprints after migration 017 exists. Failed initialization retains
the incomplete database; it must not be retried in place. The run remains
RUNNING after input population, with analytical stages pending. Run IDs are
unique within each database; callers must use a new ID and a new path for
every retry, without an external cross-database registry.

## Synthetic disclaimer

All market identifiers and values are synthetic. The SQL foundation does not provide real market-data, trading, valuation, or risk-system functionality.
