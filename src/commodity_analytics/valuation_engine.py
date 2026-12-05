"""Stage 4.2 fixed-price forward valuation and result persistence."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import math
import sqlite3
from typing import Literal

from commodity_analytics.stage4_2_config import Stage42Config


OutcomeStatus = Literal["VALUED", "EXCLUDED", "UNSUPPORTED", "BLOCKED"]


@dataclass(frozen=True)
class ValuationExecutionSummary:
    run_id: str
    coverage_status: Literal["FULL", "PARTIAL", "FAILED"]
    selected_contract_count: int
    valued_contract_count: int
    excluded_contract_count: int
    unsupported_contract_count: int
    blocked_contract_count: int


@dataclass(frozen=True)
class ContractOutcome:
    contract_id: str
    outcome_status: OutcomeStatus
    reason: str | None
    total_value_eur: float | None = None
    total_value_chf: float | None = None


@dataclass(frozen=True)
class DeliveryComponent:
    contract_id: str
    valuation_date: str
    delivery_month: str
    market_id: str
    quantity_mwh: float
    fixed_price_eur_mwh: float
    forward_price_eur_mwh: float
    direction_sign: int
    fx_date: str
    fx_rate_chf_per_eur: float
    value_eur: float
    value_chf: float


def _row_dict(cursor: sqlite3.Cursor, row: tuple[object, ...]) -> dict[str, object]:
    return {
        column[0]: value
        for column, value in zip(cursor.description or (), row, strict=True)
    }


def _month_range(start_month: str, end_month: str) -> list[str]:
    try:
        start = datetime.strptime(start_month, "%Y-%m-%d").date()
        end = datetime.strptime(end_month, "%Y-%m-%d").date()
    except ValueError:
        return []
    if start.day != 1 or end.day != 1 or end < start:
        return []

    months: list[str] = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        months.append(f"{year:04d}-{month:02d}-01")
        if month == 12:
            year, month = year + 1, 1
        else:
            month += 1
    return months


def _finite_positive(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def _blocked(
    contract_id: str,
    reason: str,
) -> ContractOutcome:
    return ContractOutcome(contract_id, "BLOCKED", reason)


def _load_run(
    connection: sqlite3.Connection,
    run_id: str,
    config: Stage42Config,
) -> None:
    cursor = connection.execute(
        """
        SELECT
            valuation_runs.portfolio_id,
            valuation_runs.valuation_date,
            valuation_runs.reporting_currency,
            valuation_runs.configuration_version,
            run_manifest.stage,
            run_manifest.configuration_version AS manifest_configuration_version,
            run_manifest.run_status
        FROM valuation_runs
        JOIN run_manifest USING (run_id)
        WHERE valuation_runs.run_id = ?
        """,
        (run_id,),
    )
    row = cursor.fetchone()
    if row is None:
        raise ValueError(f"No valuation run exists for run_id {run_id}")
    run = _row_dict(cursor, row)
    expected = {
        "portfolio_id": config.portfolio_id,
        "valuation_date": config.valuation_date.isoformat(),
        "reporting_currency": config.reporting_currency,
        "configuration_version": config.configuration_version,
        "stage": config.manifest_stage,
        "manifest_configuration_version": config.manifest_configuration_version,
    }
    mismatches = [
        f"{field}: expected {expected[field]!r}, observed {run[field]!r}"
        for field in expected
        if run[field] != expected[field]
    ]
    if mismatches:
        raise ValueError("Valuation run is not eligible: " + "; ".join(mismatches))

    existing = connection.execute(
        """
        SELECT
            EXISTS (
                SELECT 1 FROM valuation_contract_results WHERE run_id = ?
            )
            OR EXISTS (
                SELECT 1 FROM valuation_run_summary WHERE run_id = ?
            )
        """,
        (run_id, run_id),
    ).fetchone()
    if existing is not None and existing[0]:
        raise ValueError(f"Valuation outputs already exist for run_id {run_id}")
    if run["run_status"] != "RUNNING":
        raise ValueError(
            "Valuation run is not eligible: "
            f"run_status: expected 'RUNNING', observed {run['run_status']!r}"
        )


def _load_contracts(
    connection: sqlite3.Connection,
    portfolio_id: str,
) -> list[dict[str, object]]:
    cursor = connection.execute(
        """
        SELECT
            contracts.*,
            fixed_forward_terms.fixed_price_eur_mwh,
            EXISTS (
                SELECT 1
                FROM contract_control_exceptions
                WHERE contract_control_exceptions.contract_id = contracts.contract_id
                    AND contract_control_exceptions.inclusion_scope = 'VALUATION'
                    AND contract_control_exceptions.blocking_flag = 1
            ) AS has_valuation_exception
        FROM contracts
        LEFT JOIN fixed_forward_terms USING (contract_id)
        WHERE contracts.portfolio_id = ?
        ORDER BY contracts.contract_id
        """,
        (portfolio_id,),
    )
    return [_row_dict(cursor, row) for row in cursor.fetchall()]


def _load_periods(
    connection: sqlite3.Connection,
    contract_id: str,
) -> list[dict[str, object]]:
    cursor = connection.execute(
        """
        SELECT delivery_month, quantity_mwh, period_status
        FROM contract_delivery_periods
        WHERE contract_id = ?
        ORDER BY delivery_month
        """,
        (contract_id,),
    )
    return [_row_dict(cursor, row) for row in cursor.fetchall()]


def _get_fx_rate(
    connection: sqlite3.Connection,
    valuation_date: str,
    expected_quote: str,
) -> float | None:
    rows = connection.execute(
        """
        SELECT rate_chf_per_eur, currency_pair, quote_convention
        FROM fx_rates
        WHERE fx_date = ?
        """,
        (valuation_date,),
    ).fetchall()
    if len(rows) != 1:
        return None
    rate, currency_pair, quote_convention = rows[0]
    if (
        currency_pair != "EUR/CHF"
        or quote_convention != expected_quote
        or not _finite_positive(rate)
    ):
        return None
    return float(rate)


def _get_forward_price(
    connection: sqlite3.Connection,
    valuation_date: str,
    market_id: str,
    delivery_month: str,
) -> float | None:
    rows = connection.execute(
        """
        SELECT forward_price_eur_mwh
        FROM forward_curves
        WHERE valuation_date = ? AND market_id = ? AND delivery_month = ?
        """,
        (valuation_date, market_id, delivery_month),
    ).fetchall()
    if len(rows) != 1 or not _finite_positive(rows[0][0]):
        return None
    return float(rows[0][0])


def _classify_contract(
    connection: sqlite3.Connection,
    contract: dict[str, object],
    config: Stage42Config,
    fx_rate: float | None,
) -> tuple[ContractOutcome, list[DeliveryComponent]]:
    contract_id = str(contract["contract_id"])
    status = contract["contract_status"]

    if status != config.required_contract_status:
        return (
            ContractOutcome(
                contract_id,
                "EXCLUDED",
                f"Contract status {status} is not eligible for current valuation",
            ),
            [],
        )

    if contract["valuation_inclusion_flag"] != 1:
        if contract["has_valuation_exception"] == 1:
            return (
                ContractOutcome(
                    contract_id,
                    "EXCLUDED",
                    "Excluded by blocking valuation exception",
                ),
                [],
            )
        return _blocked(
            contract_id,
            "Open contract is excluded without a blocking valuation exception",
        ), []

    contract_type = contract["contract_type"]
    if config.contract_support.get(str(contract_type)) != "SUPPORTED":
        return (
            ContractOutcome(
                contract_id,
                "UNSUPPORTED",
                f"Contract type {contract_type} is not supported by Stage 4.2",
            ),
            [],
        )

    if contract["delivery_status"] != config.required_delivery_status:
        return (
            ContractOutcome(
                contract_id,
                "UNSUPPORTED",
                f"Delivery status {contract['delivery_status']} is unsupported",
            ),
            [],
        )

    conventions = {
        "quantity_unit": config.energy_unit,
        "price_currency": config.commodity_price_currency,
        "price_unit": config.commodity_price_unit,
        "reporting_currency": config.reporting_currency,
    }
    for field, expected in conventions.items():
        if contract[field] != expected:
            return _blocked(
                contract_id,
                f"Contract {field} {contract[field]!r} does not match {expected!r}",
            ), []

    direction_sign = config.sign_convention.get(str(contract["direction"]))
    if direction_sign not in (-1, 1):
        return _blocked(contract_id, "Contract direction has no approved sign"), []

    fixed_price = contract["fixed_price_eur_mwh"]
    if not _finite_positive(fixed_price):
        return _blocked(contract_id, "Fixed-forward terms are missing or invalid"), []

    periods = _load_periods(connection, contract_id)
    expected_months = _month_range(
        str(contract["delivery_start_month"]),
        str(contract["delivery_end_month"]),
    )
    actual_months = [str(period["delivery_month"]) for period in periods]
    if not expected_months or actual_months != expected_months:
        return _blocked(
            contract_id,
            "Delivery periods do not exactly cover the contract delivery range",
        ), []
    if any(period["period_status"] != "PLANNED" for period in periods):
        return _blocked(
            contract_id,
            "Pre-delivery fixed forwards must have PLANNED delivery periods",
        ), []
    if any(
        not _finite_positive(period["quantity_mwh"])
        for period in periods
    ):
        return _blocked(contract_id, "Delivery quantity is missing or invalid"), []

    valuation_date = config.valuation_date.isoformat()
    if any(month <= valuation_date for month in actual_months):
        return _blocked(
            contract_id,
            "Pre-delivery contract includes a delivery month on or before valuation date",
        ), []

    if fx_rate is None:
        return _blocked(
            contract_id,
            "Valuation-date EUR/CHF rate with CHF_PER_EUR quote is missing or invalid",
        ), []

    components: list[DeliveryComponent] = []
    for period in periods:
        delivery_month = str(period["delivery_month"])
        market_id = str(contract["market_id"])
        forward_price = _get_forward_price(
            connection,
            valuation_date,
            market_id,
            delivery_month,
        )
        if forward_price is None:
            return _blocked(
                contract_id,
                f"Forward curve is missing or invalid for {market_id} "
                f"{delivery_month}",
            ), []

        quantity = float(period["quantity_mwh"])
        eur_value = direction_sign * quantity * (forward_price - float(fixed_price))
        chf_value = eur_value * fx_rate
        if not math.isfinite(eur_value) or not math.isfinite(chf_value):
            return _blocked(contract_id, "Valuation amount is not finite"), []

        components.append(
            DeliveryComponent(
                contract_id=contract_id,
                valuation_date=valuation_date,
                delivery_month=delivery_month,
                market_id=market_id,
                quantity_mwh=quantity,
                fixed_price_eur_mwh=float(fixed_price),
                forward_price_eur_mwh=forward_price,
                direction_sign=direction_sign,
                fx_date=valuation_date,
                fx_rate_chf_per_eur=fx_rate,
                value_eur=eur_value,
                value_chf=chf_value,
            )
        )

    eur_total = sum(component.value_eur for component in components)
    chf_total = sum(component.value_chf for component in components)
    if not math.isfinite(eur_total) or not math.isfinite(chf_total):
        return _blocked(contract_id, "Contract total is not finite"), []
    return (
        ContractOutcome(contract_id, "VALUED", None, eur_total, chf_total),
        components,
    )


def _insert_blocking_validation(
    connection: sqlite3.Connection,
    run_id: str,
    contract_id: str,
    reason: str,
    checked_at: str,
) -> None:
    validation_id = f"{run_id}:STAGE42C:{contract_id}"
    connection.execute(
        """
        INSERT INTO validation_results (
            validation_result_id, run_id, dataset_name, check_name, severity,
            expected_value, observed_value, status, exception_message, checked_at
        ) VALUES (?, ?, 'VALUATION', 'FIXED_FORWARD_INPUTS', 'BLOCKING',
                  'valid valuation inputs', ?, 'FAIL', ?, ?)
        """,
        (validation_id, run_id, reason, reason, checked_at),
    )


def run_valuation(
    connection: sqlite3.Connection,
    run_id: str,
    config: Stage42Config,
    completed_at: datetime | None = None,
) -> ValuationExecutionSummary:
    """Value supported fixed forwards and persist explicit outcomes atomically."""
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id must be a non-empty string")
    if (
        config.stage != "4.2"
        or config.configuration_version != "stage4-2.0"
        or config.valuation_method != "UNDISCOUNTED_FORWARD_MARK"
        or config.discounting != "NONE"
        or config.rounding != "PRESENTATION_ONLY"
        or config.calculation_basis != "DELIVERY_MONTH"
    ):
        raise ValueError("Unsupported or inconsistent Stage 4.2 valuation policy")

    timestamp = completed_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    timestamp_text = timestamp.isoformat()

    connection.execute("SAVEPOINT stage42c_valuation")
    try:
        _load_run(connection, run_id, config)
        contracts = _load_contracts(connection, config.portfolio_id)
        if not contracts:
            raise ValueError("No contracts found for the configured portfolio")

        fx_rate = _get_fx_rate(
            connection,
            config.valuation_date.isoformat(),
            config.fx_quote_convention,
        )

        outcomes: list[ContractOutcome] = []
        components: list[DeliveryComponent] = []
        for contract in contracts:
            outcome, contract_components = _classify_contract(
                connection,
                contract,
                config,
                fx_rate,
            )
            outcomes.append(outcome)
            components.extend(contract_components)

        counts = Counter(outcome.outcome_status for outcome in outcomes)
        if counts["BLOCKED"]:
            coverage_status: Literal["FULL", "PARTIAL", "FAILED"] = "FAILED"
            manifest_status = config.failed_coverage_manifest_status
        elif counts["UNSUPPORTED"]:
            coverage_status = "PARTIAL"
            manifest_status = config.partial_coverage_manifest_status
        else:
            coverage_status = "FULL"
            manifest_status = "SUCCESS"

        for outcome in outcomes:
            connection.execute(
                """
                INSERT INTO valuation_contract_results (
                    run_id, contract_id, outcome_status, method_code,
                    policy_version, reason, total_value_eur, total_value_chf
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    outcome.contract_id,
                    outcome.outcome_status,
                    (
                        config.valuation_method
                        if outcome.outcome_status == "VALUED"
                        else None
                    ),
                    config.configuration_version,
                    outcome.reason,
                    outcome.total_value_eur,
                    outcome.total_value_chf,
                ),
            )

        for component in components:
            connection.execute(
                """
                INSERT INTO valuation_delivery_results (
                    run_id, contract_id, valuation_date, delivery_month,
                    market_id, quantity_mwh, fixed_price_eur_mwh,
                    forward_price_eur_mwh, direction_sign, fx_date,
                    fx_rate_chf_per_eur, value_eur, value_chf
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    component.contract_id,
                    component.valuation_date,
                    component.delivery_month,
                    component.market_id,
                    component.quantity_mwh,
                    component.fixed_price_eur_mwh,
                    component.forward_price_eur_mwh,
                    component.direction_sign,
                    component.fx_date,
                    component.fx_rate_chf_per_eur,
                    component.value_eur,
                    component.value_chf,
                ),
            )

        for outcome in outcomes:
            if outcome.outcome_status == "BLOCKED":
                _insert_blocking_validation(
                    connection,
                    run_id,
                    outcome.contract_id,
                    outcome.reason or "Fixed-forward inputs are blocked",
                    timestamp_text,
                )

        connection.execute(
            """
            UPDATE run_manifest
            SET run_status = ?, completed_at = ?, failure_message = ?
            WHERE run_id = ? AND run_status = 'RUNNING'
            """,
            (
                manifest_status,
                timestamp_text,
                (
                    f"{counts['BLOCKED']} contract(s) blocked"
                    if counts["BLOCKED"]
                    else None
                ),
                run_id,
            ),
        )
        if connection.execute("SELECT changes()").fetchone()[0] != 1:
            raise ValueError("Run manifest could not transition from RUNNING")

        connection.execute(
            """
            INSERT INTO valuation_run_summary (
                run_id, coverage_status, policy_version, completed_at,
                selected_contract_count, valued_contract_count,
                excluded_contract_count, unsupported_contract_count,
                blocked_contract_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                coverage_status,
                config.configuration_version,
                timestamp_text,
                len(outcomes),
                counts["VALUED"],
                counts["EXCLUDED"],
                counts["UNSUPPORTED"],
                counts["BLOCKED"],
            ),
        )

        connection.execute("RELEASE SAVEPOINT stage42c_valuation")
        return ValuationExecutionSummary(
            run_id=run_id,
            coverage_status=coverage_status,
            selected_contract_count=len(outcomes),
            valued_contract_count=counts["VALUED"],
            excluded_contract_count=counts["EXCLUDED"],
            unsupported_contract_count=counts["UNSUPPORTED"],
            blocked_contract_count=counts["BLOCKED"],
        )
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT stage42c_valuation")
        connection.execute("RELEASE SAVEPOINT stage42c_valuation")
        raise
