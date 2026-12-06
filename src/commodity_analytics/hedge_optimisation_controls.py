"""Stage 5J input slots and blocking controls."""

from commodity_analytics.parametric_controls import DATASETS
from commodity_analytics.volatility_controls import PARAMETRIC_DATASETS

ARTIFACTS = ("synthetic_hedge_universe", "optimisation_mandate")
EXTRA_DATASETS = ("historical_var_es", "contract_delivery_periods", "books", "hedge_relationships")
INPUT_DATASETS = (*DATASETS, *PARAMETRIC_DATASETS, *EXTRA_DATASETS, *ARTIFACTS)
CONTROL_NAMES = (
    "source_lineage", "input_provenance", "artifact_schema", "artifact_approval",
    "population_coverage", "physical_quantities", "direct_eligibility", "market_data_units",
    "scenario_completeness", "baseline_reconciliation", "sensitivity_reconciliation",
    "constraint_validity", "solver_status", "objective_constraint_reconciliation",
    "post_hedge_reconciliation", "output_reconciliation",
)

if len(INPUT_DATASETS) != 42 or len(set(INPUT_DATASETS)) != 42 or len(CONTROL_NAMES) != 16:
    raise RuntimeError("Stage 5J provenance and control inventories are invalid")
