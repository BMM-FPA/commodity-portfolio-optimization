"""Stage 5I run outcome."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class LimitMonitoringRunSummary:
    limit_monitoring_run_id: str
    run_status: Literal["SUCCESS", "FAILED"]
    blocking_control_count: int
    warning_control_count: int
    obligation_count: int
    result_count: int
    event_count: int
    is_reconciled: bool
