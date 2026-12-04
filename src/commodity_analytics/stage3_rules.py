"""Stage 3 allocation, lifecycle, and inclusion-control rules."""

from __future__ import annotations

from collections.abc import Mapping, Sequence


EXPECTED_CONTRACT_ALLOCATION = {
    "FIXED_PRICE_FORWARD": 250,
    "FLOATING_PRICE": 140,
    "COMMODITY_SWAP": 160,
    "EUROPEAN_CALL": 90,
    "EUROPEAN_PUT": 70,
    "SHAPED": 100,
    "VOLUME_FLEXIBLE": 70,
    "TAKE_OR_PAY": 70,
    "LOCATION_BASIS": 50,
}
EXPECTED_CONTRACT_STATUSES = {
    "OPEN": 800,
    "SETTLED": 120,
    "EXPIRED": 50,
    "TERMINATED": 30,
}
EXPECTED_DELIVERY_STATUSES = {
    "PRE_DELIVERY": 500,
    "IN_DELIVERY": 300,
    "COMPLETED": 170,
    "NOT_APPLICABLE": 30,
}
EXPECTED_OPEN_DELIVERY_STATUSES = {"PRE_DELIVERY": 500, "IN_DELIVERY": 300}
EXPECTED_OPEN_MATURITY_BUCKETS = {
    "0-3_MONTHS": 280,
    "4-12_MONTHS": 320,
    "13-24_MONTHS": 200,
}
EXPECTED_BOOK_COUNTS = {
    "BOOK-STRATEGIC-FORWARD": 300,
    "BOOK-TACTICAL-TRADING": 200,
    "BOOK-STRUCTURED-OPTIONALITY": 250,
    "BOOK-BASIS-CROSS-MARKET": 150,
    "BOOK-HEDGE": 100,
}
EXPECTED_MARKETS = {
    "APN": ("Alpine Power North", "POWER", 275),
    "APS": ("Alpine Power South", "POWER", 275),
    "HGG": ("Helvetic Gas Gate", "GAS", 225),
    "AGH": ("Alpine Gas Hub", "GAS", 225),
}
EXPECTED_COMMODITY_COUNTS = {"POWER": 550, "GAS": 450}
EXPECTED_DIRECTION_COUNTS = {"BUY": 550, "SELL": 450}
EXPECTED_COUNTERPARTY_CATEGORIES = {
    "UTILITY": 5,
    "PRODUCER": 5,
    "INDUSTRIAL": 5,
    "TRADING_HOUSE": 5,
    "FINANCIAL": 5,
}
EXPECTED_SEEDS = {
    "contract_seed": 260404,
    "schedule_seed": 260405,
    "counterparty_seed": 260406,
}
EXPECTED_MATURITY_RANGES = {
    "NOT_APPLICABLE": (),
    "0-3_MONTHS": (0, 3),
    "4-12_MONTHS": (4, 12),
    "13-24_MONTHS": (13, 24),
}


def _table(data: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = data.get(key)
    if not isinstance(value, Mapping):
        raise ValueError(f"{key} must be a TOML table")
    return value


def _count_mapping(data: Mapping[str, object], key: str) -> dict[str, int]:
    table = _table(data, key)
    counts: dict[str, int] = {}
    for name, value in table.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{key}.{name} must be a non-negative integer")
        counts[str(name)] = value
    return counts


def _validate_exact_counts(
    actual: Mapping[str, int],
    expected: Mapping[str, int],
    label: str,
) -> None:
    if dict(actual) != dict(expected):
        raise ValueError(f"{label} must equal the approved allocation")
    if sum(actual.values()) != sum(expected.values()):
        raise ValueError(f"{label} does not reconcile to its approved total")


def validate_stage3_configuration(
    stage: Mapping[str, object],
    seed_document: Mapping[str, object],
) -> None:
    """Validate Stage 3 configuration against the approved design."""
    if stage.get("stage") != "3.1":
        raise ValueError("Stage 3 configuration stage must be 3.1")
    if stage.get("configuration_version") != "stage3-1.0":
        raise ValueError("Unsupported Stage 3 configuration version")
    if stage.get("valuation_date") != "2025-12-31":
        raise ValueError("Stage 3 valuation date must be 2025-12-31")

    portfolio = _table(stage, "portfolio")
    if portfolio.get("portfolio_id") != "PORT-SYN-CHF-001":
        raise ValueError("Unexpected Stage 3 portfolio_id")
    if portfolio.get("reporting_currency") != "CHF":
        raise ValueError("Stage 3 reporting currency must be CHF")

    units = _table(stage, "units")
    expected_units = {
        "energy": "MWh",
        "commodity_price_currency": "EUR",
        "commodity_price": "EUR/MWh",
        "fx_quote_convention": "CHF_PER_EUR",
    }
    if any(units.get(key) != value for key, value in expected_units.items()):
        raise ValueError("Stage 3 currency and unit conventions are fixed")

    expected_counts = _table(stage, "expected_counts")
    if dict(expected_counts) != {
        "contracts": 1000,
        "portfolios": 1,
        "books": 5,
        "counterparties": 25,
    }:
        raise ValueError("Stage 3 expected reference and contract counts are fixed")

    _validate_exact_counts(
        _count_mapping(stage, "contract_allocation"),
        EXPECTED_CONTRACT_ALLOCATION,
        "Contract-type allocation",
    )
    if sum(EXPECTED_CONTRACT_ALLOCATION.values()) != 1000:
        raise ValueError("Approved contract allocation must total exactly 1,000")

    count_sections = (
        ("contract_status_counts", EXPECTED_CONTRACT_STATUSES),
        ("delivery_status_counts", EXPECTED_DELIVERY_STATUSES),
        ("open_delivery_status_counts", EXPECTED_OPEN_DELIVERY_STATUSES),
        ("open_maturity_bucket_counts", EXPECTED_OPEN_MATURITY_BUCKETS),
        ("commodity_counts", EXPECTED_COMMODITY_COUNTS),
        ("direction_counts", EXPECTED_DIRECTION_COUNTS),
        ("counterparty_categories", EXPECTED_COUNTERPARTY_CATEGORIES),
    )
    for section, expected in count_sections:
        _validate_exact_counts(
            _count_mapping(stage, section),
            expected,
            section.replace("_", " "),
        )

    expected_books = _sequence_of_tables(stage, "books")
    actual_books = {
        str(book.get("book_id")): int(book.get("expected_contract_count", -1))
        for book in expected_books
    }
    _validate_exact_counts(actual_books, EXPECTED_BOOK_COUNTS, "Book allocation")
    if len(expected_books) != len(EXPECTED_BOOK_COUNTS):
        raise ValueError("Stage 3 must define exactly five books")

    expected_markets = _sequence_of_tables(stage, "markets")
    actual_markets = {
        str(market.get("market_id")): (
            market.get("market_name"),
            market.get("commodity"),
            market.get("expected_contract_count"),
        )
        for market in expected_markets
    }
    if actual_markets != EXPECTED_MARKETS:
        raise ValueError("Stage 3 markets or market allocation differ from approval")
    if len(expected_markets) != len(EXPECTED_MARKETS):
        raise ValueError("Stage 3 must define exactly four synthetic markets")

    inclusion = _table(stage, "inclusion_rules")
    expected_inclusion = {
        "open_risk_inclusion_required": True,
        "open_valuation_inclusion_required": True,
        "blocking_exception_required_for_exclusion": True,
        "non_open_risk_inclusion": False,
        "non_open_valuation_inclusion": False,
    }
    if dict(inclusion) != expected_inclusion:
        raise ValueError("Stage 3 inclusion rules differ from approval")

    maturity = _table(stage, "maturity_buckets")
    actual_maturity = {
        str(name): tuple(value)
        for name, value in maturity.items()
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes))
    }
    if actual_maturity != EXPECTED_MATURITY_RANGES:
        raise ValueError("Stage 3 maturity bucket boundaries differ from approval")

    seeds = _table(seed_document, "seeds")
    actual_seeds = {key: seeds.get(key) for key in EXPECTED_SEEDS}
    if actual_seeds != EXPECTED_SEEDS:
        raise ValueError("Stage 3 seeds differ from the approved fixed seeds")


def _sequence_of_tables(
    data: Mapping[str, object], key: str
) -> list[Mapping[str, object]]:
    value = data.get(key)
    if (
        not isinstance(value, Sequence)
        or isinstance(value, (str, bytes))
        or any(not isinstance(item, Mapping) for item in value)
    ):
        raise ValueError(f"{key} must be an array of TOML tables")
    return list(value)


def validate_contract_delivery_state(
    contract_status: str,
    delivery_status: str,
    maturity_bucket: str,
) -> None:
    """Validate the approved status, delivery-state, and maturity combinations."""
    allowed = {
        "OPEN": {"PRE_DELIVERY", "IN_DELIVERY"},
        "SETTLED": {"COMPLETED"},
        "EXPIRED": {"COMPLETED"},
        "TERMINATED": {"NOT_APPLICABLE"},
    }
    if delivery_status not in allowed.get(contract_status, set()):
        raise ValueError("Invalid contract_status and delivery_status combination")
    if contract_status == "OPEN":
        if maturity_bucket not in EXPECTED_OPEN_MATURITY_BUCKETS:
            raise ValueError("OPEN contracts require an active maturity bucket")
    elif maturity_bucket != "NOT_APPLICABLE":
        raise ValueError("Non-OPEN contracts require NOT_APPLICABLE maturity")


def validate_inclusion_flags(
    contract_status: str,
    risk_inclusion_flag: bool,
    valuation_inclusion_flag: bool,
    blocking_exception_scopes: Sequence[str] = (),
) -> None:
    """Require a blocking exception for any excluded OPEN contract dimension."""
    if contract_status not in EXPECTED_CONTRACT_STATUSES:
        raise ValueError("Unknown contract_status")
    scopes = set(blocking_exception_scopes)
    if not scopes <= {"RISK", "VALUATION"}:
        raise ValueError("Blocking exception scope must be RISK or VALUATION")

    if contract_status != "OPEN":
        if risk_inclusion_flag or valuation_inclusion_flag:
            raise ValueError("Non-OPEN contracts cannot be included in current exposure")
        if scopes:
            raise ValueError("Non-OPEN contracts cannot have inclusion exceptions")
        return

    if not risk_inclusion_flag and "RISK" not in scopes:
        raise ValueError("Excluded OPEN contract requires a blocking RISK exception")
    if not valuation_inclusion_flag and "VALUATION" not in scopes:
        raise ValueError(
            "Excluded OPEN contract requires a blocking VALUATION exception"
        )
