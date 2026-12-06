"""Stage 5I provenance slots and control names."""

from commodity_analytics.parametric_controls import DATASETS
from commodity_analytics.volatility_controls import PARAMETRIC_DATASETS
from commodity_analytics.monte_carlo_controls import STAGE5E_DATASETS


BASE_DATASETS = tuple(name for name in DATASETS if not (
    name.startswith("pnl_") or name == "contract_pnl_results" or name.startswith("historical_risk_")
)) + ("contract_delivery_periods",)
HISTORICAL_DATASETS = tuple(name for name in DATASETS if (
    name.startswith("pnl_") or name == "contract_pnl_results" or name.startswith("historical_risk_")
)) + ("historical_var_es",)
MONTE_CARLO_DATASETS = (
    "monte_carlo_risk_run_summary",
    "monte_carlo_risk_inputs",
    "monte_carlo_factor_loadings",
    "monte_carlo_factorization_eigenvalues",
    "monte_carlo_risk_group_coverage",
    "monte_carlo_var_es",
    "monte_carlo_risk_batch_diagnostics",
    "monte_carlo_aggregation_reconciliation",
    "monte_carlo_risk_control_results",
)
STRESS_DATASETS = (
    "stress_scenario_run_summary",
    "stress_scenario_inputs",
    "stress_scenario_definitions",
    "stress_scenario_factor_shocks",
    "stress_scenario_group_coverage",
    "stress_scenario_pnl_results",
    "stress_scenario_aggregation_reconciliation",
    "stress_scenario_control_results",
)
ARTIFACTS = ("obligation_manifest", "limit_catalogue")
INPUT_DATASETS = (
    *BASE_DATASETS, *HISTORICAL_DATASETS, *PARAMETRIC_DATASETS, *STAGE5E_DATASETS,
    *MONTE_CARLO_DATASETS, *STRESS_DATASETS, *ARTIFACTS,
)

BLOCKING_CONTROLS = (
    "lineage_consistency", "source_eligibility", "input_provenance_integrity",
    "artifact_schema_integrity", "approval_integrity", "definition_dates_and_conflicts",
    "obligation_completeness", "group_population_integrity", "metric_unit_compatibility",
    "coverage_and_nullability", "concentration_reconciliation", "numeric_finiteness",
    "evaluation_reconciliation", "output_reconciliation",
)
WARNING_CONTROLS = ("monte_carlo_stability",)
CONTROL_NAMES = (*BLOCKING_CONTROLS, *WARNING_CONTROLS)

if len(INPUT_DATASETS) != 65 or len(set(INPUT_DATASETS)) != 65:
    raise RuntimeError("Stage 5I provenance inventory must contain 65 distinct slots")
