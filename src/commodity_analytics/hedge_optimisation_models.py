"""Stage 5J run result."""

from dataclasses import dataclass


@dataclass(frozen=True)
class HedgeOptimisationRunSummary:
    hedge_optimisation_run_id: str
    run_status: str
    coverage_status: str | None
    eligible_instrument_count: int
    issue: str | None
