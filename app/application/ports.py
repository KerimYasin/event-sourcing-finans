"""Application katmanının dış dünyadan beklediği arayüzler."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.domain.account import AccountSnapshot
from app.domain.events import DomainEvent, StoredEvent

__all__ = ["EventStore", "SnapshotStore", "StoredEvent"]


class EventStore(Protocol):
    """Append-only event deposu."""

    def append(
        self, aggregate_id: UUID, events: Sequence[DomainEvent], expected_version: int
    ) -> list[StoredEvent]:
        """Event'leri expected_version'dan sonra ekler; çakışmada ConcurrencyError fırlatır."""
        ...

    def load(
        self, aggregate_id: UUID, as_of: datetime | None = None, after_version: int = 0
    ) -> list[StoredEvent]:
        """Versiyonu after_version'dan büyük event'leri sırayla döndürür (as_of verilirse o ana kadar)."""
        ...


class SnapshotStore(Protocol):
    """Aggregate durumunun ara kopyalarını saklar."""

    def save(self, snapshot: AccountSnapshot) -> None: ...

    def load_latest(self, aggregate_id: UUID) -> AccountSnapshot | None: ...
