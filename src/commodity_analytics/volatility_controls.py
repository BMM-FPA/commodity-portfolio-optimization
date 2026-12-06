"""Stage 5E controls and independently selected source datasets."""

from commodity_analytics.parametric_controls import DATASETS

REQUIRED_UPSTREAM_DATASETS = frozenset((
    "run_manifest", "valuation_runs", "valuation_run_summary", "contracts",
    "exposure_run_summary", "contract_exposures", "exposure_aggregations",
    "pnl_run_summary", "pnl_run_inputs", "pnl_scenarios", "contract_pnl_results",
    "pnl_aggregations", "historical_risk_run_summary", "historical_risk_inputs",
    "historical_risk_group_coverage", "calendar", "forward_curves", "fx_rates", "markets",
))

PARAMETRIC_DATASETS = (
    "parametric_risk_run_summary",
    "parametric_risk_inputs",
    "parametric_risk_factors",
    "parametric_factor_covariance",
    "parametric_risk_group_coverage",
    "parametric_group_sensitivities",
    "parametric_var_es",
    "parametric_interaction_scenarios",
    "parametric_interaction_summary",
    "parametric_risk_control_results",
)

INPUT_DATASETS = (*DATASETS, *PARAMETRIC_DATASETS)

CONTROL_NAMES = (
    "source_run_eligibility",
    "source_coverage_reconciliation",
    "input_provenance_integrity",
    "scenario_date_completeness",
    "factor_return_integrity",
    "factor_identity_reconciliation",
    "ewma_weight_reconciliation",
    "ewma_estimator_reconciliation",
    "covariance_psd_integrity",
    "factor_volatility_reconciliation",
    "group_coverage_reconciliation",
    "group_sensitivity_reconciliation",
    "group_volatility_reconciliation",
    "output_reconciliation",
)

CONTROL_EXPECTATIONS = {
    "source_run_eligibility": "Successful, reconciled, matching Stage 5D and upstream runs",
    "source_coverage_reconciliation": "Reconciled Stage 5C.1 source coverage",
    "input_provenance_integrity": "36 matching input snapshots and unchanged Stage 5D tables",
    "scenario_date_completeness": "782 paired scenarios ending on the valuation date",
    "factor_return_integrity": "782 finite paired observations of 97 factors",
    "factor_identity_reconciliation": "97 Stage 5D factors and 4753 sample covariances reconcile",
    "ewma_weight_reconciliation": "782 positive increasing weights summing to one",
    "ewma_estimator_reconciliation": "Direct EWMA agrees with normalized recursion",
    "covariance_psd_integrity": "Finite symmetric covariance is PSD within tolerance",
    "factor_volatility_reconciliation": "97 finite factor volatilities match covariance diagonal",
    "group_coverage_reconciliation": "18 Stage 5D coverage snapshots match Stage 5C.1",
    "group_sensitivity_reconciliation": "1746 Stage 5D sensitivity rows and sample baselines reconcile",
    "group_volatility_reconciliation": "36 coverage-aware group volatilities reconcile",
    "output_reconciliation": "All Stage 5E output keys and counts reconcile",
}
