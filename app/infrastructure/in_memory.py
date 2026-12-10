"""Testler ve veritabanısız çalıştırma için bellek içi event ve snapshot store."""

import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

from app.domain.account import AccountSnapshot
from app.domain.errors import ConcurrencyError
from app.domain.events import AccountOpened, DomainEvent, StoredEvent


def _utc_now() -> datetime:
    return datetime.now(UTC)


class InMemoryEventStore:
    """PostgresEventStore ile aynı çakışma semantiğine sahip, thread-safe store."""

    def __init__(self, clock: Callable[[], datetime] = _utc_now) -> None:
        self._streams: dict[UUID, list[StoredEvent]] = {}
        self._lock = threading.Lock()
        self._clock = clock

    def append(
        self, aggregate_id: UUID, events: Sequence[DomainEvent], expected_version: int
    ) -> list[StoredEvent]:
        with self._lock:
            stream = self._streams.setdefault(aggregate_id, [])
            if len(stream) != expected_version:
                raise ConcurrencyError(
                    f"Beklenen versiyon {expected_version}, mevcut {len(stream)}"
                )
            stored = [
                StoredEvent(event, version, uuid4(), self._clock())
                for version, event in enumerate(events, start=expected_version + 1)
            ]
            stream.extend(stored)
            return stored

    def load(
        self,
        aggregate_id: UUID,
        as_of: datetime | None = None,
        after_version: int = 0,
        up_to_version: int | None = None,
    ) -> list[StoredEvent]:
        with self._lock:
            stream = list(self._streams.get(aggregate_id, []))
        return [
            s
            for s in stream
            if s.version > after_version
            and (up_to_version is None or s.version <= up_to_version)
            and (as_of is None or s.occurred_at <= as_of)
        ]

    def list_account_ids(self) -> list[UUID]:
        with self._lock:
            ids = [
                agg_id
                for agg_id, stream in self._streams.items()
                if any(isinstance(s.event, AccountOpened) for s in stream)
            ]
        return list(reversed(ids))


class InMemorySnapshotStore:
    def __init__(self) -> None:
        self._snapshots: dict[UUID, list[AccountSnapshot]] = {}
        self._lock = threading.Lock()

    def save(self, snapshot: AccountSnapshot) -> None:
        with self._lock:
            self._snapshots.setdefault(snapshot.account_id, []).append(snapshot)

    def load_latest(self, aggregate_id: UUID) -> AccountSnapshot | None:
        with self._lock:
            snapshots = self._snapshots.get(aggregate_id, [])
            return max(snapshots, key=lambda s: s.version, default=None)
