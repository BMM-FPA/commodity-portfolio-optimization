"""Typed metadata and control records for the valuation foundation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from types import MappingProxyType
from typing import Literal, Mapping, TypedDict


ContractType = Literal[
    "FIXED_PRICE_FORWARD",
    "FLOATING_PRICE",
    "COMMODITY_SWAP",
    "EUROPEAN_CALL",
    "EUROPEAN_PUT",
    "SHAPED",
    "VOLUME_FLEXIBLE",
    "TAKE_OR_PAY",
    "LOCATION_BASIS",
]


@dataclass(frozen=True)
class ContractValuationSupport:
    foundation_status: Literal["FOUNDATION_ONLY"]
    calculation_supported: Literal[False]
    future_prerequisites: tuple[str, ...]


CONTRACT_VALUATION_SUPPORT: Mapping[
    ContractType, ContractValuationSupport
] = MappingProxyType(
    {
        "FIXED_PRICE_FORWARD": ContractValuationSupport(
            "FOUNDATION_ONLY",
            False,
            ("Delivery-month market-mark policy.",),
        ),
        "FLOATING_PRICE": ContractValuationSupport(
            "FOUNDATION_ONLY",
            False,
            ("Fixing/reset convention and reference-market fixing data.",),
        ),
        "COMMODITY_SWAP": ContractValuationSupport(
            "FOUNDATION_ONLY",
            False,
            ("Payment/settlement treatment and discount factors.",),
        ),
        "EUROPEAN_CALL": ContractValuationSupport(
            "FOUNDATION_ONLY",
            False,
            ("Volatility inputs, discount factors, and an approved option model.",),
        ),
        "EUROPEAN_PUT": ContractValuationSupport(
            "FOUNDATION_ONLY",
            False,
            ("Volatility inputs, discount factors, and an approved option model.",),
        ),
        "SHAPED": ContractValuationSupport(
            "FOUNDATION_ONLY",
            False,
            ("Intramonth profile-block prices; available curves are monthly.",),
        ),
        "VOLUME_FLEXIBLE": ContractValuationSupport(
            "FOUNDATION_ONLY",
            False,
            ("Nomination/scenario quantities and an approved exercise policy.",),
        ),
        "TAKE_OR_PAY": ContractValuationSupport(
            "FOUNDATION_ONLY",
            False,
            ("Actual takes, shortfall/make-up state, and settlement policy.",),
        ),
        "LOCATION_BASIS": ContractValuationSupport(
            "FOUNDATION_ONLY",
            False,
            ("Approved source/target and direction semantics with matching market marks.",),
        ),
    }
)


class ValuationRunMetadata(TypedDict):
    run_id: str
    stage: Literal["4.1"]
    configuration_version: str
    valuation_date: date
    portfolio_id: str
    reporting_currency: str
    run_status: Literal["RUNNING", "SUCCESS", "FAILED"]


class ValuationInputProvenance(TypedDict):
    run_id: str
    dataset_name: Literal[
        "CONTRACTS",
        "FORWARD_CURVES",
        "SPOT_SETTLEMENT",
        "FX_RATES",
    ]
    as_of_date: date | None
    source_version: str
    seed_id: int | None
    record_count: int
    content_fingerprint: str | None


class ValuationControlRecord(TypedDict):
    run_id: str
    check_name: str
    dataset_name: str
    severity: Literal["INFO", "WARNING", "BLOCKING"]
    expected_value: str | None
    observed_value: str | None
    status: Literal["PASS", "FAIL", "WARN"]
    exception_message: str | None
    checked_at: datetime
