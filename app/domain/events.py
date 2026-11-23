"""Hesap aggregate'ine ait domain event'leri (immutable)."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID


@dataclass(frozen=True)
class AccountOpened:
    """Yeni bir hesap açıldı."""

    account_id: UUID
    owner: str
    currency: str


@dataclass(frozen=True)
class MoneyDeposited:
    """Hesaba para yatırıldı."""

    account_id: UUID
    amount: Decimal
    description: str = ""


@dataclass(frozen=True)
class MoneyWithdrawn:
    """Hesaptan para çekildi."""

    account_id: UUID
    amount: Decimal
    description: str = ""


DomainEvent = AccountOpened | MoneyDeposited | MoneyWithdrawn


@dataclass(frozen=True)
class StoredEvent:
    """Event store'a kaydedilmiş bir event ve meta verisi."""

    event: DomainEvent
    version: int
    event_id: UUID
    occurred_at: datetime
