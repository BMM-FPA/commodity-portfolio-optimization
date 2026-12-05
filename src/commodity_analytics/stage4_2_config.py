"""Typed Stage 4.2 valuation-policy loading and validation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import tomllib
from types import MappingProxyType

from commodity_analytics.stage3_config import load_stage3_config
from commodity_analytics.stage4_config import Stage4Config, load_stage4_config


EXPECTED_CONTRACT_SUPPORT = {
    "FIXED_PRICE_FORWARD": "SUPPORTED",
    "FLOATING_PRICE": "UNSUPPORTED",
    "COMMODITY_SWAP": "UNSUPPORTED",
    "EUROPEAN_CALL": "UNSUPPORTED",
    "EUROPEAN_PUT": "UNSUPPORTED",
    "SHAPED": "UNSUPPORTED",
    "VOLUME_FLEXIBLE": "UNSUPPORTED",
    "TAKE_OR_PAY": "UNSUPPORTED",
    "LOCATION_BASIS": "UNSUPPORTED",
}
EXPECTED_RESULT_STATUSES = {
    "valued": "VALUED",
    "excluded": "EXCLUDED",
    "unsupported": "UNSUPPORTED",
    "blocked": "BLOCKED",
}
EXPECTED_RUN_STATUSES = ("RUNNING", "SUCCESS", "FAILED")
EXPECTED_COVERAGE_STATUSES = ("FULL", "PARTIAL", "FAILED")


@dataclass(frozen=True)
class Stage42Config:
    stage: str
    configuration_version: str
    valuation_date: date
    portfolio_id: str
    reporting_currency: str
    energy_unit: str
    commodity_price_currency: str
    commodity_price_unit: str
    fx_quote_convention: str
    valuation_method: str
    discounting: str
    rounding: str
    calculation_basis: str
    contract_support: Mapping[str, str]
    required_contract_status: str
    required_delivery_status: str
    in_delivery_outcome: str
    non_open_outcome: str
    exception_excluded_outcome: str
    result_statuses: Mapping[str, str]
    sign_convention: Mapping[str, int]
    valuation_date_source: str
    input_as_of_date_rule: str
    first_forward_delivery_month: str
    manifest_stage: str
    manifest_configuration_version: str
    foundation_stage: str
    foundation_configuration_version: str
    run_statuses: tuple[str, ...]
    successful_manifest_means: str
    coverage_statuses: tuple[str, ...]
    full_coverage_rule: str
    partial_coverage_rule: str
    failed_coverage_rule: str
    non_open_exclusions_reduce_coverage: bool
    partial_coverage_manifest_status: str
    failed_coverage_manifest_status: str


def _read_toml(path: str | Path, label: str) -> Mapping[str, object]:
    with Path(path).open("rb") as file:
        result = tomllib.load(file)
    if not isinstance(result, Mapping):
        raise ValueError(f"{label} must contain a TOML table")
    return result


def _table(data: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = data.get(key)
    if not isinstance(value, Mapping):
        raise ValueError(f"{key} must be a TOML table")
    return value


def _string(data: Mapping[str, object], key: str, section: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{section}.{key} must be a non-empty string")
    return value


def _boolean(data: Mapping[str, object], key: str, section: str) -> bool:
    value = data.get(key)
    if not isinstance(value, bool):
        raise ValueError(f"{section}.{key} must be a boolean")
    return value


def _string_sequence(
    data: Mapping[str, object], key: str, section: str
) -> tuple[str, ...]:
    value = data.get(key)
    if (
        not isinstance(value, Sequence)
        or isinstance(value, (str, bytes))
        or any(not isinstance(item, str) or not item for item in value)
    ):
        raise ValueError(f"{section}.{key} must be an array of strings")
    return tuple(value)


def _validate_exact_mapping(
    actual: Mapping[str, object],
    expected: Mapping[str, object],
    label: str,
) -> None:
    if dict(actual) != dict(expected):
        raise ValueError(f"{label} differs from the approved Stage 4.2 policy")


def _validate_conventions(
    stage4_values: Mapping[str, object],
    foundation: Stage4Config,
    stage3_values: Mapping[str, object],
) -> None:
    foundation_values = {
        field: getattr(foundation, field)
        for field in (
            "valuation_date",
            "portfolio_id",
            "reporting_currency",
            "energy_unit",
            "commodity_price_currency",
            "commodity_price_unit",
            "fx_quote_convention",
        )
    }
    for field, stage3_value in stage3_values.items():
        if stage4_values[field] != foundation_values[field]:
            raise ValueError(f"{field} must match Stage 4.1 configuration")
        if stage4_values[field] != stage3_value:
            raise ValueError(f"{field} must match Stage 3 configuration")


def load_stage4_2_config(
    stage4_2_path: str | Path,
    stage4_1_path: str | Path,
    stage3_path: str | Path,
    seeds_path: str | Path,
) -> Stage42Config:
    """Load Stage 4.2 policy and validate its upstream and lifecycle contracts."""
    data = _read_toml(stage4_2_path, "Stage 4.2 configuration")

    if data.get("stage") != "4.2":
        raise ValueError("Stage 4.2 configuration stage must be 4.2")
    if data.get("configuration_version") != "stage4-2.0":
        raise ValueError("Unsupported Stage 4.2 configuration version")

    try:
        valuation_date = date.fromisoformat(_string(data, "valuation_date", "root"))
    except ValueError as error:
        raise ValueError("valuation_date must be an ISO-8601 date") from error

    portfolio = _table(data, "portfolio")
    units = _table(data, "units")
    valuation_policy = _table(data, "valuation_policy")
    contract_support = _table(data, "contract_support")
    eligibility = _table(data, "contract_eligibility")
    result_statuses = _table(data, "result_statuses")
    sign_convention = _table(data, "sign_convention")
    date_rules = _table(data, "valuation_date_rules")
    manifest = _table(data, "manifest_compatibility")
    coverage = _table(data, "coverage_rules")

    _validate_exact_mapping(
        contract_support,
        EXPECTED_CONTRACT_SUPPORT,
        "contract_support",
    )
    _validate_exact_mapping(result_statuses, EXPECTED_RESULT_STATUSES, "result_statuses")
    _validate_exact_mapping(sign_convention, {"BUY": 1, "SELL": -1}, "sign_convention")

    run_statuses = _string_sequence(manifest, "run_statuses", "manifest_compatibility")
    if run_statuses != EXPECTED_RUN_STATUSES:
        raise ValueError("manifest run_statuses differ from the approved lifecycle")
    coverage_statuses = _string_sequence(
        coverage, "coverage_statuses", "coverage_rules"
    )
    if coverage_statuses != EXPECTED_COVERAGE_STATUSES:
        raise ValueError("coverage statuses differ from the approved lifecycle")

    stage3 = load_stage3_config(stage3_path, seeds_path)
    stage4_1 = load_stage4_config(stage4_1_path, stage3_path, seeds_path)
    stage4_values = {
        "valuation_date": valuation_date,
        "portfolio_id": _string(portfolio, "portfolio_id", "portfolio"),
        "reporting_currency": _string(portfolio, "reporting_currency", "portfolio"),
        "energy_unit": _string(units, "energy", "units"),
        "commodity_price_currency": _string(
            units, "commodity_price_currency", "units"
        ),
        "commodity_price_unit": _string(units, "commodity_price", "units"),
        "fx_quote_convention": _string(units, "fx_quote_convention", "units"),
    }
    stage3_values = {
        "valuation_date": stage3.valuation_date,
        "portfolio_id": stage3.portfolio_id,
        "reporting_currency": stage3.reporting_currency,
        "energy_unit": stage3.energy_unit,
        "commodity_price_currency": stage3.commodity_price_currency,
        "commodity_price_unit": stage3.commodity_price_unit,
        "fx_quote_convention": stage4_1.fx_quote_convention,
    }
    _validate_conventions(
        stage4_values,
        stage4_1,
        stage3_values,
    )

    if _string(valuation_policy, "method", "valuation_policy") != (
        "UNDISCOUNTED_FORWARD_MARK"
    ):
        raise ValueError("Unsupported valuation method")
    if _string(valuation_policy, "discounting", "valuation_policy") != "NONE":
        raise ValueError("Stage 4.2 policy does not support discounting")
    if _string(valuation_policy, "rounding", "valuation_policy") != (
        "PRESENTATION_ONLY"
    ):
        raise ValueError("Rounding must be presentation-only")
    if _string(valuation_policy, "calculation_basis", "valuation_policy") != (
        "DELIVERY_MONTH"
    ):
        raise ValueError("Stage 4.2 calculation basis must be DELIVERY_MONTH")

    if _string(eligibility, "required_contract_status", "contract_eligibility") != "OPEN":
        raise ValueError("Stage 4.2 supports OPEN contracts only")
    if _string(eligibility, "required_delivery_status", "contract_eligibility") != (
        "PRE_DELIVERY"
    ):
        raise ValueError("Stage 4.2 supports PRE_DELIVERY contracts only")
    if _string(eligibility, "in_delivery_outcome", "contract_eligibility") != (
        "UNSUPPORTED"
    ):
        raise ValueError("IN_DELIVERY contracts must be marked UNSUPPORTED")
    if _string(eligibility, "non_open_outcome", "contract_eligibility") != "EXCLUDED":
        raise ValueError("Non-open contracts must be marked EXCLUDED")
    if _string(
        eligibility, "exception_excluded_outcome", "contract_eligibility"
    ) != "EXCLUDED":
        raise ValueError("Exception-excluded contracts must be marked EXCLUDED")

    if _string(date_rules, "source", "valuation_date_rules") != (
        "STAGE3_VALUATION_DATE"
    ):
        raise ValueError("Valuation date must be sourced from Stage 3")
    if not _boolean(date_rules, "must_match_stage3", "valuation_date_rules"):
        raise ValueError("Valuation date must match Stage 3")
    if not _boolean(date_rules, "must_match_stage4_1", "valuation_date_rules"):
        raise ValueError("Valuation date must match Stage 4.1")
    if _string(date_rules, "input_as_of_date", "valuation_date_rules") != (
        "EXACT_VALUATION_DATE"
    ):
        raise ValueError("Input as-of dates must equal the valuation date")
    if _string(
        date_rules, "first_forward_delivery_month", "valuation_date_rules"
    ) != "NEXT_CALENDAR_MONTH":
        raise ValueError("Forward curves must start at the next calendar month")

    if _string(manifest, "required_stage", "manifest_compatibility") != "4.2":
        raise ValueError("Stage 4.2 manifest stage must be 4.2")
    if _string(
        manifest, "required_configuration_version", "manifest_compatibility"
    ) != "stage4-2.0":
        raise ValueError("Stage 4.2 manifest configuration version must be stage4-2.0")
    if _string(manifest, "foundation_stage", "manifest_compatibility") != "4.1":
        raise ValueError("Stage 4.2 requires a Stage 4.1 foundation")
    if _string(
        manifest, "foundation_configuration_version", "manifest_compatibility"
    ) != "stage4-1.0":
        raise ValueError("Stage 4.2 requires Stage 4.1 configuration stage4-1.0")
    successful_manifest_means = _string(
        manifest, "successful_manifest_means", "manifest_compatibility"
    )
    if successful_manifest_means != "ENGINE_EXECUTION_COMPLETED":
        raise ValueError("Manifest SUCCESS semantics differ from the approved policy")

    if _string(coverage, "full_when", "coverage_rules") != (
        "ALL_ELIGIBLE_CONTRACTS_VALUED"
    ):
        raise ValueError("FULL coverage requires all eligible contracts to be valued")
    if _string(coverage, "partial_when", "coverage_rules") != (
        "UNSUPPORTED_OPEN_CONTRACT_EXISTS"
    ):
        raise ValueError("Unsupported open contracts must result in PARTIAL coverage")
    if _string(coverage, "failed_when", "coverage_rules") != (
        "BLOCKING_CONTROL_FAILURE"
    ):
        raise ValueError("Blocking control failures must result in FAILED coverage")
    non_open_exclusions_reduce_coverage = _boolean(
        coverage, "non_open_exclusions_reduce_coverage", "coverage_rules"
    )
    if non_open_exclusions_reduce_coverage:
        raise ValueError("Non-open exclusions do not reduce coverage")
    partial_manifest_status = _string(
        coverage, "partial_coverage_manifest_status", "coverage_rules"
    )
    failed_manifest_status = _string(
        coverage, "failed_coverage_manifest_status", "coverage_rules"
    )
    if partial_manifest_status != "SUCCESS" or failed_manifest_status != "FAILED":
        raise ValueError("Coverage and manifest lifecycle mapping is invalid")

    return Stage42Config(
        stage="4.2",
        configuration_version="stage4-2.0",
        valuation_date=valuation_date,
        portfolio_id=_string(portfolio, "portfolio_id", "portfolio"),
        reporting_currency=_string(portfolio, "reporting_currency", "portfolio"),
        energy_unit=_string(units, "energy", "units"),
        commodity_price_currency=_string(
            units, "commodity_price_currency", "units"
        ),
        commodity_price_unit=_string(units, "commodity_price", "units"),
        fx_quote_convention=_string(units, "fx_quote_convention", "units"),
        valuation_method="UNDISCOUNTED_FORWARD_MARK",
        discounting="NONE",
        rounding="PRESENTATION_ONLY",
        calculation_basis="DELIVERY_MONTH",
        contract_support=MappingProxyType(dict(contract_support)),
        required_contract_status="OPEN",
        required_delivery_status="PRE_DELIVERY",
        in_delivery_outcome="UNSUPPORTED",
        non_open_outcome="EXCLUDED",
        exception_excluded_outcome="EXCLUDED",
        result_statuses=MappingProxyType(dict(result_statuses)),
        sign_convention=MappingProxyType({"BUY": 1, "SELL": -1}),
        valuation_date_source="STAGE3_VALUATION_DATE",
        input_as_of_date_rule="EXACT_VALUATION_DATE",
        first_forward_delivery_month="NEXT_CALENDAR_MONTH",
        manifest_stage="4.2",
        manifest_configuration_version="stage4-2.0",
        foundation_stage="4.1",
        foundation_configuration_version="stage4-1.0",
        run_statuses=run_statuses,
        successful_manifest_means=successful_manifest_means,
        coverage_statuses=coverage_statuses,
        full_coverage_rule="ALL_ELIGIBLE_CONTRACTS_VALUED",
        partial_coverage_rule="UNSUPPORTED_OPEN_CONTRACT_EXISTS",
        failed_coverage_rule="BLOCKING_CONTROL_FAILURE",
        non_open_exclusions_reduce_coverage=False,
        partial_coverage_manifest_status=partial_manifest_status,
        failed_coverage_manifest_status=failed_manifest_status,
    )
