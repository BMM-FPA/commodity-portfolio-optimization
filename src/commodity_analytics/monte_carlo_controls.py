"""Stage 5F provenance datasets and control policy."""

from commodity_analytics.parametric_controls import DATASETS
from commodity_analytics.volatility_controls import PARAMETRIC_DATASETS

STAGE5E_DATASETS = (
    "volatility_forecast_run_summary",
    "volatility_forecast_inputs",
    "volatility_forecast_weights",
    "volatility_forecast_factors",
    "volatility_forecast_covariance",
    "volatility_forecast_group_coverage",
    "volatility_forecast_group_volatility",
    "volatility_forecast_control_results",
)

INPUT_DATASETS = (*DATASETS, *PARAMETRIC_DATASETS, *STAGE5E_DATASETS)

CONTROL_EXPECTATIONS = {
    "source_run_eligibility": "Successful, reconciled Stage 5E and Stage 5D runs with matching lineage",
    "source_coverage_reconciliation": "Stage 5E and Stage 5D coverage match the source coverage",
    "input_provenance_integrity": "All 44 source snapshots are present and unchanged",
    "factor_identity_reconciliation": "The ordered 97 Stage 5D factors match Stage 5E",
    "covariance_input_reconciliation": "The 4753 Stage 5E covariance entries are complete and finite",
    "covariance_factorization_integrity": "The adjusted covariance and symmetric root reconstruct within tolerance",
    "rng_policy_integrity": "Fixed seed, generator, runtime and simulation policy match configuration",
    "simulation_integrity": "All 100000 simulated factor vectors and diagnostics are finite",
    "scenario_pnl_integrity": "EUR and CHF group P&L streams reconcile to sensitivities",
    "group_coverage_reconciliation": "All 18 coverage classifications match upstream",
    "group_sensitivity_reconciliation": "All 1746 Stage 5D group sensitivities reconcile",
    "portfolio_aggregation_reconciliation": "All scenario P&L sums reconcile across five dimensions",
    "var_es_reconciliation": "All result ranks, tails, signs and statistics reconcile",
    "output_reconciliation": "All Stage 5F output keys and expected record counts reconcile",
    "simulation_stability": "Batch stability diagnostics are within policy tolerance",
}

BLOCKING_CONTROLS = tuple(name for name in CONTROL_EXPECTATIONS if name != "simulation_stability")
WARNING_CONTROLS = ("simulation_stability",)
CONTROL_NAMES = (*BLOCKING_CONTROLS, *WARNING_CONTROLS)
