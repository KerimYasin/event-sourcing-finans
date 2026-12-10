"""Kullanıcı niyetini temsil eden komutlar."""

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID


@dataclass(frozen=True)
class OpenAccount:
    account_id: UUID
    owner: str
    currency: str


@dataclass(frozen=True)
class Deposit:
    account_id: UUID
    amount: Decimal
    description: str = ""


@dataclass(frozen=True)
class Withdraw:
    account_id: UUID
    amount: Decimal
    description: str = ""


@dataclass(frozen=True)
class DepositFiat:
    account_id: UUID
    asset: str
    amount: Decimal
    reference: str = ""


@dataclass(frozen=True)
class ExecuteMarketOrder:
    account_id: UUID
    order_id: UUID
    pair: str
    side: str
    quantity: Decimal


@dataclass(frozen=True)
class PlaceLimitOrder:
    account_id: UUID
    order_id: UUID
    pair: str
    side: str
    quantity: Decimal
    limit_price: Decimal


@dataclass(frozen=True)
class FillOrder:
    account_id: UUID
    order_id: UUID
    fill_quantity: Decimal | None = None
    execution_price: Decimal | None = None


@dataclass(frozen=True)
class CancelOrder:
    account_id: UUID
    order_id: UUID
    reason: str = "USER_REQUESTED"


@dataclass(frozen=True)
class MatchOpenOrders:
    account_id: UUID
