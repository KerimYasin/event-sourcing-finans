"""HTTP request/response şemaları (Pydantic v2, Decimal tabanlı)."""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class OpenAccountRequest(BaseModel):
    owner: str = Field(min_length=1, max_length=100, examples=["Kerim"])
    currency: str = Field(default="TRY", pattern=r"^[A-Z]{3,5}$", examples=["TRY"])


class MoneyRequest(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2, examples=["100.00"])
    description: str = Field(default="", max_length=200)


class FiatDepositRequest(BaseModel):
    asset: str = Field(default="TRY", min_length=3, max_length=5, examples=["TRY"])
    amount: Decimal = Field(gt=0, max_digits=24, decimal_places=8, examples=["100000.00"])
    reference: str = Field(default="", max_length=200, examples=["FAST Havale"])


class MarketOrderRequest(BaseModel):
    pair: str = Field(min_length=5, max_length=12, examples=["BTC/TRY"])
    side: str = Field(min_length=3, max_length=4, examples=["BUY"])
    quantity: Decimal = Field(gt=0, max_digits=24, decimal_places=8, examples=["0.01"])


class LimitOrderRequest(BaseModel):
    pair: str = Field(min_length=5, max_length=12, examples=["BTC/TRY"])
    side: str = Field(min_length=3, max_length=4, examples=["BUY"])
    quantity: Decimal = Field(gt=0, max_digits=24, decimal_places=8, examples=["0.01"])
    limit_price: Decimal = Field(gt=0, max_digits=24, decimal_places=8, examples=["2000000.00"])


class FillOrderRequest(BaseModel):
    fill_quantity: Decimal | None = Field(
        default=None, gt=0, max_digits=24, decimal_places=8, examples=["0.005"]
    )
    execution_price: Decimal | None = Field(
        default=None, gt=0, max_digits=24, decimal_places=8, examples=["1990000.00"]
    )


class CancelOrderRequest(BaseModel):
    reason: str = Field(default="USER_REQUESTED", max_length=200)


class AssetBalanceResponse(BaseModel):
    available: Decimal
    locked: Decimal
    total: Decimal


class OrderResponse(BaseModel):
    order_id: UUID
    pair: str
    side: str
    price: Decimal
    quantity: Decimal
    filled_quantity: Decimal
    remaining_quantity: Decimal
    locked_asset: str
    locked_remaining: Decimal
    status: str


class AccountResponse(BaseModel):
    account_id: UUID
    owner: str
    currency: str
    balance: Decimal
    balances: dict[str, AssetBalanceResponse]
    version: int


class BalanceResponse(BaseModel):
    account_id: UUID
    balance: Decimal
    currency: str
    balances: dict[str, AssetBalanceResponse]
    version: int
    as_of: datetime | None = None
    up_to_version: int | None = None


class EventResponse(BaseModel):
    event_id: UUID
    version: int
    event_type: str
    occurred_at: datetime
    data: dict[str, Any]


class TradeCommandResponse(BaseModel):
    account: AccountResponse
    order: OrderResponse | None = None
    events: list[EventResponse]


class PriceQuoteResponse(BaseModel):
    pair: str
    price: Decimal
    source: str
    fetched_at: datetime
    is_stale: bool


class MarketPricesResponse(BaseModel):
    prices: dict[str, PriceQuoteResponse]


class ReplayStepResponse(BaseModel):
    version: int
    event_id: UUID
    event_type: str
    occurred_at: datetime
    data: dict[str, Any]
    balances: dict[str, AssetBalanceResponse]


class ReplayResponse(BaseModel):
    account_id: UUID
    as_of: datetime | None = None
    up_to_version: int | None = None
    final_version: int
    final_balances: dict[str, AssetBalanceResponse]
    open_orders: list[OrderResponse]
    steps: list[ReplayStepResponse]
