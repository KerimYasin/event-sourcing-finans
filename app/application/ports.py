"""Application katmanının dış dünyadan beklediği arayüzler."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from app.domain.account import AccountSnapshot
from app.domain.events import DomainEvent, StoredEvent

__all__ = ["EventStore", "PriceFeed", "PriceQuote", "SnapshotStore", "StoredEvent"]


@dataclass(frozen=True)
class PriceQuote:
    """Harici fiyat kaynağından veya cache/fallback'ten alınan parite fiyatı."""

    pair: str
    price: Decimal
    source: str
    fetched_at: datetime
    is_stale: bool = False


class EventStore(Protocol):
    """Append-only event deposu."""

    def append(
        self, aggregate_id: UUID, events: Sequence[DomainEvent], expected_version: int
    ) -> list[StoredEvent]:
        """Event'leri expected_version'dan sonra ekler; çakışmada ConcurrencyError fırlatır."""
        ...

    def load(
        self,
        aggregate_id: UUID,
        as_of: datetime | None = None,
        after_version: int = 0,
        up_to_version: int | None = None,
    ) -> list[StoredEvent]:
        """Event'leri versiyon sırasıyla döndürür (as_of ve/veya up_to_version filtresiyle)."""
        ...

    def list_account_ids(self) -> list[UUID]:
        """Event store'da kayıtlı tüm hesap kimliklerini döndürür."""
        ...


class SnapshotStore(Protocol):
    """Aggregate durumunun ara kopyalarını saklar."""

    def save(self, snapshot: AccountSnapshot) -> None: ...

    def load_latest(self, aggregate_id: UUID) -> AccountSnapshot | None: ...


class PriceFeed(Protocol):
    """Pariteler için Decimal fiyat sağlayan arayüz."""

    def get_price(self, pair: str) -> PriceQuote: ...

    def get_prices(self, pairs: Sequence[str] | None = None) -> dict[str, PriceQuote]: ...
