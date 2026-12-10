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
    """Hesaba ana para biriminden para yatırıldı (geriye dönük uyumlu)."""

    account_id: UUID
    amount: Decimal
    description: str = ""


@dataclass(frozen=True)
class MoneyWithdrawn:
    """Hesaptan ana para biriminden para çekildi (geriye dönük uyumlu)."""

    account_id: UUID
    amount: Decimal
    description: str = ""


@dataclass(frozen=True)
class FiatDeposited:
    """Hesabın belirli bir varlığına (TRY/USDT/BTC/ETH) bakiye yatırıldı."""

    account_id: UUID
    asset: str
    amount: Decimal
    reference: str = ""


@dataclass(frozen=True)
class MarketOrderExecuted:
    """Piyasa emri anlık fiyattan gerçekleştirildi."""

    account_id: UUID
    order_id: UUID
    pair: str
    side: str
    quantity: Decimal
    price: Decimal
    total: Decimal
    price_source: str


@dataclass(frozen=True)
class LimitOrderPlaced:
    """Limit emri açıldı ve gerekli bakiye kilitlendi."""

    account_id: UUID
    order_id: UUID
    pair: str
    side: str
    quantity: Decimal
    limit_price: Decimal
    locked_asset: str
    locked_amount: Decimal


@dataclass(frozen=True)
class OrderFilled:
    """Açık limit emri kısmen veya tamamen eşleşti."""

    account_id: UUID
    order_id: UUID
    pair: str
    side: str
    fill_quantity: Decimal
    execution_price: Decimal
    fill_total: Decimal
    released_locked: Decimal
    remaining_quantity: Decimal
    is_fully_filled: bool


@dataclass(frozen=True)
class OrderCancelled:
    """Açık/kısmi limit emri iptal edildi ve kalan kilitli tutar serbest bırakıldı."""

    account_id: UUID
    order_id: UUID
    pair: str
    released_asset: str
    released_amount: Decimal
    reason: str = "USER_REQUESTED"


@dataclass(frozen=True)
class FeeCharged:
    """Alım-satım veya emir eşleşmesi komisyonu kesildi."""

    account_id: UUID
    order_id: UUID
    asset: str
    amount: Decimal
    fee_rate: Decimal
    reason: str


DomainEvent = (
    AccountOpened
    | MoneyDeposited
    | MoneyWithdrawn
    | FiatDeposited
    | MarketOrderExecuted
    | LimitOrderPlaced
    | OrderFilled
    | OrderCancelled
    | FeeCharged
)


@dataclass(frozen=True)
class StoredEvent:
    """Event store'a kaydedilmiş bir event ve meta verisi."""

    event: DomainEvent
    version: int
    event_id: UUID
    occurred_at: datetime
