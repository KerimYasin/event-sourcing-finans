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
