from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.errors import ConcurrencyError
from app.domain.events import (
    AccountOpened,
    FeeCharged,
    FiatDeposited,
    LimitOrderPlaced,
    MarketOrderExecuted,
    MoneyDeposited,
    MoneyWithdrawn,
    OrderCancelled,
    OrderFilled,
)
from app.infrastructure.in_memory import InMemoryEventStore
from app.infrastructure.mapper import from_record, to_record


@pytest.mark.parametrize(
    "event",
    [
        AccountOpened(uuid4(), "Kerim", "TRY"),
        MoneyDeposited(uuid4(), Decimal("12.345"), "maaş"),
        MoneyWithdrawn(uuid4(), Decimal("0.01")),
        FiatDeposited(uuid4(), "TRY", Decimal("50000.00"), "FAST"),
        MarketOrderExecuted(
            uuid4(),
            uuid4(),
            "BTC/TRY",
            "BUY",
            Decimal("0.01000000"),
            Decimal("2443887.00"),
            Decimal("24438.87"),
            "binance",
        ),
        LimitOrderPlaced(
            uuid4(),
            uuid4(),
            "BTC/TRY",
            "BUY",
            Decimal("0.01000000"),
            Decimal("2200000.00"),
            "TRY",
            Decimal("22000.00"),
        ),
        OrderFilled(
            uuid4(),
            uuid4(),
            "BTC/TRY",
            "BUY",
            Decimal("0.00500000"),
            Decimal("2150000.00"),
            Decimal("10750.00"),
            Decimal("11000.00"),
            Decimal("0.00500000"),
            False,
        ),
        OrderCancelled(uuid4(), uuid4(), "BTC/TRY", "TRY", Decimal("11000.00"), "USER_REQUESTED"),
        FeeCharged(
            uuid4(),
            uuid4(),
            "BTC",
            Decimal("0.00001000"),
            Decimal("0.001"),
            "MARKET_ORDER",
        ),
    ],
)
def test_mapper_round_trip(event) -> None:
    event_type, payload = to_record(event)

    assert event_type == type(event).__name__
    assert all(not isinstance(v, (Decimal, float)) for v in payload.values())
    assert from_record(event_type, payload) == event


def test_in_memory_append_and_load() -> None:
    store = InMemoryEventStore()
    account_id = uuid4()
    events = [AccountOpened(account_id, "Kerim", "TRY"), MoneyDeposited(account_id, Decimal("5"))]

    store.append(account_id, events, expected_version=0)
    loaded = store.load(account_id)

    assert [s.event for s in loaded] == events
    assert [s.version for s in loaded] == [1, 2]
    assert store.load(account_id, up_to_version=1) == loaded[:1]


def test_in_memory_rejects_stale_version() -> None:
    store = InMemoryEventStore()
    account_id = uuid4()
    store.append(account_id, [AccountOpened(account_id, "Kerim", "TRY")], expected_version=0)

    with pytest.raises(ConcurrencyError):
        store.append(account_id, [MoneyDeposited(account_id, Decimal("1"))], expected_version=0)


def test_load_unknown_aggregate_returns_empty() -> None:
    assert InMemoryEventStore().load(uuid4()) == []
