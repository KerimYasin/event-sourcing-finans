import threading
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.api.routes import get_event_store
from app.domain.errors import ConcurrencyError
from app.domain.events import AccountOpened, DomainEvent, MoneyDeposited, StoredEvent
from app.infrastructure.event_store import PostgresEventStore

pytestmark = pytest.mark.integration


class BarrierEventStore:
    """load() sonrası tüm istekleri bekletir; böylece hepsi aynı versiyonu okur."""

    def __init__(self, inner: PostgresEventStore, parties: int) -> None:
        self._inner = inner
        self._barrier = threading.Barrier(parties)

    def append(
        self, aggregate_id: UUID, events: Sequence[DomainEvent], expected_version: int
    ) -> list[StoredEvent]:
        return self._inner.append(aggregate_id, events, expected_version)

    def load(
        self,
        aggregate_id: UUID,
        as_of: datetime | None = None,
        after_version: int = 0,
        up_to_version: int | None = None,
    ) -> list[StoredEvent]:
        stored = self._inner.load(aggregate_id, as_of, after_version, up_to_version)
        self._barrier.wait(timeout=10)
        return stored

    def list_account_ids(self) -> list[UUID]:
        return self._inner.list_account_ids()


def test_store_rejects_stale_expected_version(pg_store: PostgresEventStore) -> None:
    account_id = uuid4()
    pg_store.append(account_id, [AccountOpened(account_id, "Kerim", "TRY")], expected_version=0)
    pg_store.append(account_id, [MoneyDeposited(account_id, Decimal("10"))], expected_version=1)

    with pytest.raises(ConcurrencyError):
        pg_store.append(account_id, [MoneyDeposited(account_id, Decimal("10"))], expected_version=1)

    assert [s.version for s in pg_store.load(account_id)] == [1, 2]


def test_store_round_trip(pg_store: PostgresEventStore) -> None:
    account_id = uuid4()
    events = [AccountOpened(account_id, "Kerim", "TRY"), MoneyDeposited(account_id, Decimal("12.34"), "maaş")]

    pg_store.append(account_id, events, expected_version=0)

    assert [s.event for s in pg_store.load(account_id)] == events


def test_concurrent_requests_one_gets_409(pg_store: PostgresEventStore) -> None:
    app = create_app()
    app.dependency_overrides[get_event_store] = lambda: pg_store
    client = TestClient(app)
    account_id = client.post("/accounts", json={"owner": "Kerim", "currency": "TRY"}).json()["account_id"]
    client.post(f"/accounts/{account_id}/deposit", json={"amount": "100"})

    barrier_store = BarrierEventStore(pg_store, parties=2)
    app.dependency_overrides[get_event_store] = lambda: barrier_store

    def withdraw() -> int:
        return client.post(f"/accounts/{account_id}/withdraw", json={"amount": "10"}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(lambda _: withdraw(), range(2)))

    assert statuses == [200, 409]
    app.dependency_overrides[get_event_store] = lambda: pg_store
    balance = client.get(f"/accounts/{account_id}/balance").json()
    assert balance["balance"] == "90"
    assert balance["version"] == 3
