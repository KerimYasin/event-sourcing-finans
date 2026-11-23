from decimal import Decimal
from uuid import uuid4

import pytest

from app.application.commands import Deposit, OpenAccount, Withdraw
from app.application.handlers import AccountHandlers
from app.domain.errors import (
    AccountAlreadyExists,
    AccountNotFound,
    ConcurrencyError,
    InsufficientFunds,
)
from app.domain.events import AccountOpened, MoneyDeposited, MoneyWithdrawn
from app.infrastructure.in_memory import InMemoryEventStore


@pytest.fixture
def store() -> InMemoryEventStore:
    return InMemoryEventStore()


@pytest.fixture
def handlers(store: InMemoryEventStore) -> AccountHandlers:
    return AccountHandlers(store)


def test_full_flow_persists_events(handlers: AccountHandlers, store: InMemoryEventStore) -> None:
    account_id = uuid4()

    handlers.open_account(OpenAccount(account_id, "Kerim", "TRY"))
    handlers.deposit(Deposit(account_id, Decimal("100"), "maaş"))
    account = handlers.withdraw(Withdraw(account_id, Decimal("40")))

    assert account.balance == Decimal("60")
    assert account.version == 3
    assert [s.event for s in store.load(account_id)] == [
        AccountOpened(account_id, "Kerim", "TRY"),
        MoneyDeposited(account_id, Decimal("100"), "maaş"),
        MoneyWithdrawn(account_id, Decimal("40")),
    ]
    assert handlers.get_account(account_id).balance == Decimal("60")


def test_open_twice_fails(handlers: AccountHandlers) -> None:
    account_id = uuid4()
    handlers.open_account(OpenAccount(account_id, "Kerim", "TRY"))

    with pytest.raises(AccountAlreadyExists):
        handlers.open_account(OpenAccount(account_id, "Kerim", "TRY"))


def test_unknown_account(handlers: AccountHandlers) -> None:
    with pytest.raises(AccountNotFound):
        handlers.deposit(Deposit(uuid4(), Decimal("1")))
    with pytest.raises(AccountNotFound):
        handlers.get_account(uuid4())
    with pytest.raises(AccountNotFound):
        handlers.get_history(uuid4())


def test_insufficient_funds_writes_nothing(
    handlers: AccountHandlers, store: InMemoryEventStore
) -> None:
    account_id = uuid4()
    handlers.open_account(OpenAccount(account_id, "Kerim", "TRY"))

    with pytest.raises(InsufficientFunds):
        handlers.withdraw(Withdraw(account_id, Decimal("1")))
    assert len(store.load(account_id)) == 1


def test_stale_write_raises_concurrency_error(store: InMemoryEventStore) -> None:
    account_id = uuid4()
    AccountHandlers(store).open_account(OpenAccount(account_id, "Kerim", "TRY"))
    store.append(account_id, [MoneyDeposited(account_id, Decimal("5"))], expected_version=1)

    with pytest.raises(ConcurrencyError):
        store.append(account_id, [MoneyDeposited(account_id, Decimal("5"))], expected_version=1)
