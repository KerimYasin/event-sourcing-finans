"""Account aggregate'i: durum yalnızca event'lerin replay edilmesiyle kurulur."""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from app.domain.errors import (
    AccountAlreadyExists,
    AccountNotFound,
    InsufficientFunds,
    InvalidAmount,
)
from app.domain.events import AccountOpened, DomainEvent, MoneyDeposited, MoneyWithdrawn


@dataclass(frozen=True)
class AccountSnapshot:
    """Belirli bir versiyondaki hesap durumunun kopyası."""

    account_id: UUID
    version: int
    owner: str | None
    currency: str | None
    balance: Decimal
    is_open: bool


class Account:
    """Banka hesabı. Komut metotları event üretir, durumu yalnızca apply() değiştirir."""

    def __init__(self, account_id: UUID) -> None:
        self.id: UUID = account_id
        self.owner: str | None = None
        self.currency: str | None = None
        self.balance: Decimal = Decimal("0")
        self.is_open: bool = False
        self.version: int = 0

    @classmethod
    def from_history(cls, account_id: UUID, events: Iterable[DomainEvent]) -> "Account":
        """Event dizisini sırayla uygulayarak hesabı yeniden kurar."""
        account = cls(account_id)
        for event in events:
            account.apply(event)
        return account

    @classmethod
    def from_snapshot(cls, snapshot: AccountSnapshot) -> "Account":
        """Hesabı snapshot'tan kurar; sonraki event'ler apply() ile eklenir."""
        account = cls(snapshot.account_id)
        account.owner = snapshot.owner
        account.currency = snapshot.currency
        account.balance = snapshot.balance
        account.is_open = snapshot.is_open
        account.version = snapshot.version
        return account

    def to_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            account_id=self.id,
            version=self.version,
            owner=self.owner,
            currency=self.currency,
            balance=self.balance,
            is_open=self.is_open,
        )

    def apply(self, event: DomainEvent) -> None:
        """Tek bir event'i duruma uygular ve versiyonu artırır."""
        match event:
            case AccountOpened(owner=owner, currency=currency):
                self.owner = owner
                self.currency = currency
                self.is_open = True
            case MoneyDeposited(amount=amount):
                self.balance += amount
            case MoneyWithdrawn(amount=amount):
                self.balance -= amount
            case _:
                raise TypeError(f"Bilinmeyen event: {type(event).__name__}")
        self.version += 1

    def open(self, owner: str, currency: str) -> list[DomainEvent]:
        """Hesabı açan event'i üretir."""
        if self.is_open:
            raise AccountAlreadyExists(f"Hesap zaten açık: {self.id}")
        return [AccountOpened(account_id=self.id, owner=owner, currency=currency)]

    def deposit(self, amount: Decimal, description: str = "") -> list[DomainEvent]:
        """Para yatırma event'ini üretir."""
        self._ensure_open()
        _ensure_positive(amount)
        return [MoneyDeposited(account_id=self.id, amount=amount, description=description)]

    def withdraw(self, amount: Decimal, description: str = "") -> list[DomainEvent]:
        """Para çekme event'ini üretir; bakiye negatife düşemez."""
        self._ensure_open()
        _ensure_positive(amount)
        if amount > self.balance:
            raise InsufficientFunds(f"Yetersiz bakiye: {self.balance} < {amount}")
        return [MoneyWithdrawn(account_id=self.id, amount=amount, description=description)]

    def _ensure_open(self) -> None:
        if not self.is_open:
            raise AccountNotFound(f"Hesap bulunamadı: {self.id}")


def _ensure_positive(amount: Decimal) -> None:
    if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
        raise InvalidAmount(f"Geçersiz tutar: {amount!r}")
