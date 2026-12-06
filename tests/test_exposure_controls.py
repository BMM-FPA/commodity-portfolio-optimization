from dataclasses import replace

import pytest

from commodity_analytics.exposure_controls import (
    AGGREGATION_COLUMNS,
    aggregate_exposures,
    aggregation_reconciles,
)
from commodity_analytics.exposure_engine import _insert_aggregations
from commodity_analytics.exposure_models import (
    ContractExposure,
    ExposureOutcomeStatus,
)
from test_exposure_foundation_schema import create_database, seed_run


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


@pytest.mark.parametrize(
    ("positions", "expected_buy", "expected_sell", "expected_net"),
    [
        ([("BUY", 3.0), ("BUY", 2.0)], 5.0, 0.0, 5.0),
        ([("SELL", 3.0), ("SELL", 2.0)], 0.0, 5.0, -5.0),
        ([("BUY", 10.0), ("SELL", 5.0)], 10.0, 5.0, 5.0),
        ([("BUY", 0.25), ("SELL", 0.25)], 0.25, 0.25, 0.0),
        ([("BUY", 0.1), ("SELL", 0.2), ("BUY", 0.3)], 0.4, 0.2, 0.2),
    ],
)
def test_aggregated_quantities_satisfy_exact_sql_relationships(
    tmp_path, positions, expected_buy, expected_sell, expected_net
):
    exposures = tuple(
        replace(
            _exposure(f"C-{index}", direction=direction, quantity=quantity),
            run_id="TEST-VAL-RUN",
        )
        for index, (direction, quantity) in enumerate(positions)
    )
    aggregations = aggregate_exposures(exposures)
    expected_groups = {
        (level, str(getattr(exposure, attribute)))
        for exposure in exposures
        for level, (attribute, _) in AGGREGATION_COLUMNS.items()
    }
    assert {(row.aggregation_level, row.aggregation_key) for row in aggregations} == expected_groups
    portfolio = next(row for row in aggregations if row.aggregation_level == "PORTFOLIO")
    assert portfolio.contract_count == len(exposures) == len(positions)
    assert (portfolio.buy_quantity_mwh, portfolio.sell_quantity_mwh, portfolio.net_mwh) == (
        expected_buy, expected_sell, expected_net
    )
    if len(positions) == 3:
        assert sum(row.net_mwh for row in exposures) != portfolio.net_mwh
    for row in aggregations:
        attribute = AGGREGATION_COLUMNS[row.aggregation_level][0]
        members = [exposure for exposure in exposures if str(getattr(exposure, attribute)) == row.aggregation_key]
        assert row.contract_count == len(members)
        assert row.buy_quantity_mwh == sum(member.buy_quantity_mwh for member in members)
        assert row.sell_quantity_mwh == sum(member.sell_quantity_mwh for member in members)
        assert row.gross_positive_mwh == row.buy_quantity_mwh
        assert row.gross_negative_mwh == -row.sell_quantity_mwh
        assert row.net_mwh == row.gross_positive_mwh + row.gross_negative_mwh
        assert row.absolute_gross_mwh == row.buy_quantity_mwh + row.sell_quantity_mwh
    assert aggregation_reconciles(exposures, aggregations)
    connection = create_database(tmp_path / "exposure.sqlite")
    try:
        seed_run(connection)
        _insert_aggregations(connection, aggregations)
        persisted = connection.execute("""
            SELECT aggregation_level, aggregation_key, buy_quantity_mwh, sell_quantity_mwh,
                   gross_positive_mwh, gross_negative_mwh, net_mwh, absolute_gross_mwh
            FROM exposure_aggregations ORDER BY aggregation_level, aggregation_key
        """).fetchall()
        assert persisted == [
            (row.aggregation_level, row.aggregation_key, row.buy_quantity_mwh, row.sell_quantity_mwh,
             row.gross_positive_mwh, row.gross_negative_mwh, row.net_mwh, row.absolute_gross_mwh)
            for row in aggregations
        ]
    finally:
        connection.close()
