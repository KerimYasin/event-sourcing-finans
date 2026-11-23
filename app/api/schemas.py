"""HTTP request/response şemaları (Pydantic v2)."""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class OpenAccountRequest(BaseModel):
    owner: str = Field(min_length=1, max_length=100, examples=["Kerim"])
    currency: str = Field(default="TRY", pattern=r"^[A-Z]{3}$", examples=["TRY"])


class MoneyRequest(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2, examples=["100.00"])
    description: str = Field(default="", max_length=200)


class AccountResponse(BaseModel):
    account_id: UUID
    owner: str
    currency: str
    balance: Decimal
    version: int


class BalanceResponse(BaseModel):
    account_id: UUID
    balance: Decimal
    currency: str
    version: int
    as_of: datetime | None = None


class EventResponse(BaseModel):
    event_id: UUID
    version: int
    event_type: str
    occurred_at: datetime
    data: dict[str, Any]
