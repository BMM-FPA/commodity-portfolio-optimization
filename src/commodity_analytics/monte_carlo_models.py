"""Records returned by Stage 5F."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class MonteCarloRiskRunSummary:
    monte_carlo_run_id: str
    run_status: Literal["SUCCESS", "FAILED"]
    coverage_status: Literal["FULL", "PARTIAL", "FAILED"]
    blocking_control_count: int
    warning_control_count: int
    is_reconciled: bool
