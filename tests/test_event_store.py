from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.errors import ConcurrencyError
from app.domain.events import AccountOpened, MoneyDeposited, MoneyWithdrawn
from app.infrastructure.in_memory import InMemoryEventStore
from app.infrastructure.mapper import from_record, to_record


@pytest.mark.parametrize(
    "event",
    [
        AccountOpened(uuid4(), "Kerim", "TRY"),
        MoneyDeposited(uuid4(), Decimal("12.345"), "maaş"),
        MoneyWithdrawn(uuid4(), Decimal("0.01")),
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


def test_in_memory_rejects_stale_version() -> None:
    store = InMemoryEventStore()
    account_id = uuid4()
    store.append(account_id, [AccountOpened(account_id, "Kerim", "TRY")], expected_version=0)

    with pytest.raises(ConcurrencyError):
        store.append(account_id, [MoneyDeposited(account_id, Decimal("1"))], expected_version=0)


def test_load_unknown_aggregate_returns_empty() -> None:
    assert InMemoryEventStore().load(uuid4()) == []
