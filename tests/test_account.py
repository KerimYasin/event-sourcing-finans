from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.account import Account
from app.domain.errors import (
    AccountAlreadyExists,
    AccountNotFound,
    InsufficientFunds,
    InvalidAmount,
)
from app.domain.events import AccountOpened, MoneyDeposited, MoneyWithdrawn


def opened_account() -> Account:
    account_id = uuid4()
    return Account.from_history(account_id, [AccountOpened(account_id, "Kerim", "TRY")])


def test_replay_rebuilds_state() -> None:
    account_id = uuid4()
    history = [
        AccountOpened(account_id, "Kerim", "TRY"),
        MoneyDeposited(account_id, Decimal("100.50")),
        MoneyWithdrawn(account_id, Decimal("30.25")),
        MoneyDeposited(account_id, Decimal("0.10")),
    ]

    account = Account.from_history(account_id, history)

    assert account.is_open
    assert account.owner == "Kerim"
    assert account.currency == "TRY"
    assert account.balance == Decimal("70.35")
    assert account.version == 4


def test_command_methods_do_not_mutate_state() -> None:
    account = opened_account()

    events = account.deposit(Decimal("10"))

    assert events == [MoneyDeposited(account.id, Decimal("10"))]
    assert account.balance == Decimal("0")
    assert account.version == 1


def test_open_produces_event() -> None:
    account = Account(uuid4())

    assert account.open("Kerim", "TRY") == [AccountOpened(account.id, "Kerim", "TRY")]


def test_cannot_open_twice() -> None:
    with pytest.raises(AccountAlreadyExists):
        opened_account().open("Kerim", "TRY")


def test_insufficient_funds() -> None:
    account = opened_account()
    account.apply(MoneyDeposited(account.id, Decimal("50")))

    with pytest.raises(InsufficientFunds):
        account.withdraw(Decimal("50.01"))


def test_can_withdraw_entire_balance() -> None:
    account = opened_account()
    account.apply(MoneyDeposited(account.id, Decimal("50")))

    assert account.withdraw(Decimal("50")) == [MoneyWithdrawn(account.id, Decimal("50"))]


@pytest.mark.parametrize("amount", [Decimal("0"), Decimal("-5"), Decimal("NaN"), Decimal("Infinity"), 10.0])
def test_invalid_amount(amount: Decimal) -> None:
    account = opened_account()

    with pytest.raises(InvalidAmount):
        account.deposit(amount)
    with pytest.raises(InvalidAmount):
        account.withdraw(amount)


def test_operations_on_unopened_account() -> None:
    account = Account(uuid4())

    with pytest.raises(AccountNotFound):
        account.deposit(Decimal("10"))
    with pytest.raises(AccountNotFound):
        account.withdraw(Decimal("10"))


def test_events_are_immutable() -> None:
    event = MoneyDeposited(uuid4(), Decimal("1"))

    with pytest.raises(AttributeError):
        event.amount = Decimal("2")  # type: ignore[misc]
