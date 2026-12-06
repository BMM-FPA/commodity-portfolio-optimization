"""Stage 5G provenance datasets and blocking controls."""

from commodity_analytics.parametric_controls import DATASETS, MARKET_DATASETS
from commodity_analytics.volatility_controls import PARAMETRIC_DATASETS

INPUT_DATASETS = (*DATASETS, *PARAMETRIC_DATASETS)

CONTROL_EXPECTATIONS = {
    "source_run_eligibility": "Stage 5D is successful, reconciled, and configuration matched",
    "source_coverage_reconciliation": "All 18 Stage 5C.1 coverage groups match Stage 5D",
    "input_provenance_integrity": "All 36 source and Stage 5D output fingerprints match",
    "factor_identity_reconciliation": "The exact ordered 97 Stage 5D factors are present",
    "base_curve_mapping": "All valuation-date market/rank prices and CHF_PER_EUR reconcile",
    "scenario_definition_integrity": "Eight versioned synthetic scenario definitions match configuration",
    "factor_shock_integrity": "Each scenario has 97 finite ordered simple-return shocks",
    "group_sensitivity_reconciliation": "All 1746 coverage-aware Stage 5D sensitivities reconcile",
    "group_coverage_reconciliation": "All 18 Stage 5C.1 classifications are preserved",
    "pnl_revaluation_reconciliation": "Scenario EUR and CHF P&L components are finite and exact",
    "commodity_fx_interaction_reconciliation": "CHF conversion and commodity/FX cross-term reconcile",
    "aggregation_reconciliation": "All supported group P&L sums reconcile to portfolio",
    "output_reconciliation": "All expected scenario, shock, group, and control records reconcile",
}

CONTROL_NAMES = tuple(CONTROL_EXPECTATIONS)
BLOCKING_CONTROLS = CONTROL_NAMES

SCENARIO_IDS = (
    "PARALLEL_COMMODITY_UP_20",
    "PARALLEL_COMMODITY_DOWN_20",
    "POWER_DOWN_GAS_UP",
    "MARKET_BASIS_SPLIT",
    "FRONT_END_RALLY",
    "WINTER_SEASONAL_PREMIUM",
    "EUR_WEAKENS_CHF_STRENGTHENS_10",
    "COMBINED_ENERGY_DOWN_CHF_STRENGTH",
)

STAGE5G_DATASETS = (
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

EXPECTED_COUNTS = {
    "stress_scenario_inputs": 36,
    "stress_scenario_definitions": 8,
    "stress_scenario_factor_shocks": 776,
    "stress_scenario_group_coverage": 18,
    "stress_scenario_pnl_results": 288,
    "stress_scenario_aggregation_reconciliation": 80,
    "stress_scenario_control_results": 13,
}
