from dataclasses import replace

from commodity_analytics.exposure_controls import (
    aggregate_exposures,
    aggregation_reconciles,
)
from commodity_analytics.exposure_models import (
    ContractExposure,
    ExposureOutcomeStatus,
)


def _exposure(
    contract_id: str,
    *,
    direction: str,
    quantity: float,
    outcome: ExposureOutcomeStatus = "VALUED",
    value_eur: float | None = 100.0,
    value_chf: float | None = 95.0,
) -> ContractExposure:
    buy = quantity if direction == "BUY" else 0.0
    sell = quantity if direction == "SELL" else 0.0
    net_value_eur = value_eur if outcome == "VALUED" else None
    net_value_chf = value_chf if outcome == "VALUED" else None
    return ContractExposure(
        run_id="RUN-1",
        contract_id=contract_id,
        portfolio_id="PORT-1",
        book_id="BOOK-1",
        commodity="POWER",
        market_id="APN",
        contract_type="FIXED_PRICE_FORWARD",
        contract_status="OPEN",
        delivery_status="PRE_DELIVERY",
        direction=direction,
        maturity_bucket="0-3_MONTHS",
        valuation_inclusion_flag=1,
        outcome_status=outcome,
        buy_quantity_mwh=buy,
        sell_quantity_mwh=sell,
        gross_positive_mwh=buy,
        gross_negative_mwh=-sell,
        net_mwh=buy - sell,
        absolute_gross_mwh=buy + sell,
        gross_positive_value_eur=max(net_value_eur, 0.0)
        if net_value_eur is not None
        else None,
        gross_negative_value_eur=min(net_value_eur, 0.0)
        if net_value_eur is not None
        else None,
        net_value_eur=net_value_eur,
        net_value_chf=net_value_chf,
        blocking_reason="unsupported" if outcome == "UNSUPPORTED" else None,
    )


def test_aggregations_reconcile_all_dimensions_and_outcome_counts():
    exposures = (
        _exposure("C-1", direction="BUY", quantity=10.0),
        _exposure(
            "C-2",
            direction="SELL",
            quantity=5.0,
            outcome="UNSUPPORTED",
            value_eur=None,
            value_chf=None,
        ),
    )

    aggregations = aggregate_exposures(exposures)

    assert len(aggregations) == 7
    portfolio = next(row for row in aggregations if row.aggregation_level == "PORTFOLIO")
    assert portfolio.contract_count == 2
    assert portfolio.valued_contract_count == 1
    assert portfolio.unsupported_contract_count == 1
    assert portfolio.buy_quantity_mwh == 10.0
    assert portfolio.sell_quantity_mwh == 5.0
    assert portfolio.net_mwh == 5.0
    assert portfolio.net_value_eur == 100.0
    assert portfolio.net_value_chf == 95.0
    assert aggregation_reconciles(exposures, aggregations)


def test_aggregation_reconciliation_detects_corrupted_value_or_group():
    exposures = (_exposure("C-1", direction="BUY", quantity=10.0),)
    aggregations = aggregate_exposures(exposures)
    corrupted = (
        replace(aggregations[0], net_mwh=aggregations[0].net_mwh + 1.0),
        *aggregations[1:],
    )

    assert not aggregation_reconciles(exposures, corrupted)
    assert not aggregation_reconciles(exposures, aggregations[:-1])
