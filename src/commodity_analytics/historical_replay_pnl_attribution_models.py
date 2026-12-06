"""Records returned by Stage 5H historical replay P&L attribution."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class HistoricalReplayAttributionRunSummary:
    attribution_run_id: str
    run_status: Literal["SUCCESS", "FAILED"]
    coverage_status: Literal["FULL", "PARTIAL", "FAILED"]
    blocking_control_count: int
    is_reconciled: bool
