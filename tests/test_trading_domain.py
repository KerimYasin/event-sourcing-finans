from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.account import Account
from app.domain.errors import (
    InsufficientFunds,
    InvalidAmount,
    InvalidFillQuantity,
    InvalidOrderPrice,
    InvalidOrderSide,
    OrderNotActive,
    OrderNotFound,
    UnsupportedAsset,
    UnsupportedPair,
)
from app.domain.events import (
    AccountOpened,
    FeeCharged,
    FiatDeposited,
    LimitOrderPlaced,
    MarketOrderExecuted,
    OrderCancelled,
    OrderFilled,
)
from app.domain.models import Asset, OrderStatus


def opened_account_with_try(amount: Decimal = Decimal("100000.00")) -> Account:
    account_id = uuid4()
    account = Account.from_history(
        account_id,
        [
            AccountOpened(account_id, "Kerim", "TRY"),
            FiatDeposited(account_id, "TRY", amount, "FAST"),
        ],
    )
    return account


def test_market_buy_produces_execution_and_fee_events_with_exact_decimals() -> None:
    account = opened_account_with_try(Decimal("100000.00"))
    order_id = uuid4()

    events = account.execute_market_order(
        order_id=order_id,
        pair="BTC/TRY",
        side="BUY",
        quantity=Decimal("0.01000000"),
        price=Decimal("2500000.00"),
        price_source="binance",
        fee_rate=Decimal("0.001"),
    )

    assert len(events) == 2
    assert isinstance(events[0], MarketOrderExecuted)
    assert isinstance(events[1], FeeCharged)
    assert events[0].total == Decimal("25000.00")
    assert events[1].asset == "BTC"
    assert events[1].amount == Decimal("0.00001000")
    # Komut metodu durumu mutasyona uğratmamalı
    assert account.available_balance(Asset.TRY) == Decimal("100000.00")

    for e in events:
        account.apply(e)

    assert account.available_balance(Asset.TRY) == Decimal("75000.00")
    assert account.available_balance(Asset.BTC) == Decimal("0.00999000")
    assert account.locked_balance(Asset.TRY) == Decimal("0")
    assert account.locked_balance(Asset.BTC) == Decimal("0")


def test_market_sell_deducts_base_and_charges_quote_fee() -> None:
    account = opened_account_with_try(Decimal("0.01"))
    account.apply(FiatDeposited(account.id, "BTC", Decimal("0.50000000")))

    events = account.execute_market_order(
        order_id=uuid4(),
        pair="BTC/TRY",
        side="SELL",
        quantity=Decimal("0.20000000"),
        price=Decimal("2500000.00"),
        price_source="binance",
        fee_rate=Decimal("0.001"),
    )
    for e in events:
        account.apply(e)

    # 0.2 * 2_500_000 = 500_000 TRY, %0.1 komisyon = 500 TRY
    assert account.available_balance(Asset.BTC) == Decimal("0.30000000")
    assert account.available_balance(Asset.TRY) == Decimal("499500.01")


def test_limit_buy_locks_and_cancel_unlocks_funds() -> None:
    account = opened_account_with_try(Decimal("50000.00"))
    order_id = uuid4()

    placed = account.place_limit_order(
        order_id=order_id,
        pair="ETH/TRY",
        side="BUY",
        quantity=Decimal("0.50000000"),
        limit_price=Decimal("60000.00"),
    )
    assert len(placed) == 1
    assert isinstance(placed[0], LimitOrderPlaced)
    account.apply(placed[0])

    assert account.available_balance(Asset.TRY) == Decimal("20000.00")
    assert account.locked_balance(Asset.TRY) == Decimal("30000.00")
    assert account.get_balance(Asset.TRY).total == Decimal("50000.00")
    assert account.orders[order_id].status is OrderStatus.OPEN

    cancelled = account.cancel_order(order_id, reason="CHANGED_MIND")
    assert len(cancelled) == 1
    assert isinstance(cancelled[0], OrderCancelled)
    account.apply(cancelled[0])

    assert account.available_balance(Asset.TRY) == Decimal("50000.00")
    assert account.locked_balance(Asset.TRY) == Decimal("0.00")
    assert account.orders[order_id].status is OrderStatus.CANCELLED

    with pytest.raises(OrderNotActive):
        account.cancel_order(order_id)


def test_limit_order_partial_fill_with_price_improvement_and_remaining_cancel() -> None:
    account = opened_account_with_try(Decimal("100000.00"))
    order_id = uuid4()

    # 0.02 BTC @ 2_000_000 TRY => 40_000 TRY kilitlenir
    for e in account.place_limit_order(
        order_id=order_id,
        pair="BTC/TRY",
        side="BUY",
        quantity=Decimal("0.02000000"),
        limit_price=Decimal("2000000.00"),
    ):
        account.apply(e)

    assert account.available_balance(Asset.TRY) == Decimal("60000.00")
    assert account.locked_balance(Asset.TRY) == Decimal("40000.00")

    # Yarısı (0.01 BTC) daha iyi fiyattan 1_900_000 TRY ile eşleşsin
    # 20_000 TRY kilit çözülür, 19_000 TRY harcanır, 1_000 TRY iade edilir
    fill_events = account.fill_order(
        order_id=order_id,
        fill_quantity=Decimal("0.01000000"),
        execution_price=Decimal("1900000.00"),
        fee_rate=Decimal("0.001"),
    )
    assert isinstance(fill_events[0], OrderFilled)
    assert isinstance(fill_events[1], FeeCharged)
    for e in fill_events:
        account.apply(e)

    assert account.orders[order_id].status is OrderStatus.PARTIALLY_FILLED
    assert account.available_balance(Asset.TRY) == Decimal("61000.00")
    assert account.locked_balance(Asset.TRY) == Decimal("20000.00")
    assert account.available_balance(Asset.BTC) == Decimal("0.00999000")

    # Kalan 0.01 BTC'yi iptal et => kalan 20_000 TRY serbest kalmalı
    for e in account.cancel_order(order_id):
        account.apply(e)

    assert account.available_balance(Asset.TRY) == Decimal("81000.00")
    assert account.locked_balance(Asset.TRY) == Decimal("0.00")
    assert account.orders[order_id].status is OrderStatus.CANCELLED


def test_domain_rejects_floats_and_invalid_inputs() -> None:
    account = opened_account_with_try(Decimal("100000.00"))

    with pytest.raises(InvalidAmount):
        account.deposit_fiat("TRY", 10.5)  # type: ignore[arg-type]
    with pytest.raises(UnsupportedAsset):
        account.deposit_fiat("DOGE", Decimal("10"))
    with pytest.raises(UnsupportedPair):
        account.place_limit_order(uuid4(), "DOGE/TRY", "BUY", Decimal("1"), Decimal("10"))
    with pytest.raises(InvalidOrderSide):
        account.place_limit_order(uuid4(), "BTC/TRY", "HOLD", Decimal("0.01"), Decimal("100000"))
    with pytest.raises(InsufficientFunds):
        account.place_limit_order(uuid4(), "BTC/TRY", "BUY", Decimal("1"), Decimal("2000000"))
    with pytest.raises(OrderNotFound):
        account.cancel_order(uuid4())

    order_id = uuid4()
    account.apply(
        account.place_limit_order(
            order_id, "BTC/TRY", "BUY", Decimal("0.01"), Decimal("2000000.00")
        )[0]
    )
    with pytest.raises(InvalidOrderPrice):
        account.fill_order(order_id, Decimal("0.005"), Decimal("2000001.00"))
    with pytest.raises(InvalidFillQuantity):
        account.fill_order(order_id, Decimal("0.02"), Decimal("1900000.00"))
