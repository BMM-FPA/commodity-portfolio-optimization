"""Stage 5H source datasets, provenance and blocking controls."""

from commodity_analytics.parametric_controls import DATASETS
from commodity_analytics.volatility_controls import PARAMETRIC_DATASETS

INPUT_DATASETS = (*DATASETS, *PARAMETRIC_DATASETS)

REQUIRED_SOURCE_DATASETS = frozenset((
    "run_manifest", "valuation_runs", "valuation_run_summary", "contracts",
    "exposure_run_summary", "contract_exposures", "exposure_aggregations",
    "pnl_run_summary", "pnl_run_inputs", "pnl_scenarios", "contract_pnl_results",
    "pnl_aggregations", "historical_risk_run_summary", "historical_risk_inputs",
    "historical_risk_group_coverage", "calendar", "forward_curves", "fx_rates", "markets",
))

CONTROL_EXPECTATIONS = {
    "source_run_eligibility": "Stage 5D and all upstream runs are successful and reconciled",
    "source_coverage_reconciliation": "All 18 Stage 5C.1 and Stage 5D groups match",
    "input_provenance_integrity": "All 36 source and Stage 5D fingerprints match",
    "factor_identity_reconciliation": "The approved ordered 97-factor panel is present",
    "scenario_panel_integrity": "All 782 paired Stage 5B scenarios and returns reconcile",
    "sensitivity_reconciliation": "All coverage-aware Stage 5D sensitivities reconcile",
    "factor_contribution_reconciliation": "97 factor contributions reconcile to commodity plus FX",
    "fx_attribution_reconciliation": "EUR/CHF FX contribution matches the Stage 5D sensitivity",
    "interaction_reconciliation": "CHF interaction matches Stage 5D and exact replay P&L",
    "residual_tolerance_and_investigation": "All supported residuals are within tolerance",
    "coverage_output_reconciliation": "Stage 5C.1 classifications and output null rules are preserved",
    "inactive_zero_reconciliation": "Inactive group zeros follow zero sensitivity and P&L checks",
    "aggregation_reconciliation": "All supported group totals reconcile across dimensions/currencies",
    "output_reconciliation": "All expected scenario, factor, group and control records reconcile",
}

CONTROL_NAMES = tuple(CONTROL_EXPECTATIONS)
BLOCKING_CONTROLS = CONTROL_NAMES

HISTORICAL_REPLAY_ATTRIBUTION_DATASETS = (
    "historical_replay_pnl_attribution_run_summary",
    "historical_replay_pnl_attribution_inputs",
    "historical_replay_pnl_attribution_group_coverage",
    "historical_replay_pnl_attribution_factor_contributions",
    "historical_replay_pnl_attribution_group_components",
    "historical_replay_pnl_attribution_aggregation_reconciliation",
    "historical_replay_pnl_attribution_control_results",
)

EXPECTED_COUNTS = {
    "historical_replay_pnl_attribution_inputs": 36,
    "historical_replay_pnl_attribution_group_coverage": 18,
    "historical_replay_pnl_attribution_factor_contributions": 1_365_372,
    "historical_replay_pnl_attribution_group_components": 14_076,
    "historical_replay_pnl_attribution_aggregation_reconciliation": 7_820,
    "historical_replay_pnl_attribution_control_results": 14,
}
