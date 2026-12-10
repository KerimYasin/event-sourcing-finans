"""Account aggregate'i: çoklu varlık bakiyeleri ve emirler yalnızca event replay ile kurulur."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from decimal import Decimal
from uuid import UUID

from app.domain.errors import (
    AccountAlreadyExists,
    AccountNotFound,
    InsufficientFunds,
    InvalidAmount,
    InvalidFillQuantity,
    InvalidOrderPrice,
    OrderNotActive,
    OrderNotFound,
)
from app.domain.events import (
    AccountOpened,
    DomainEvent,
    FeeCharged,
    FiatDeposited,
    LimitOrderPlaced,
    MarketOrderExecuted,
    MoneyDeposited,
    MoneyWithdrawn,
    OrderCancelled,
    OrderFilled,
)
from app.domain.models import (
    CORE_ASSETS,
    Asset,
    AssetBalance,
    LimitOrder,
    OrderSide,
    OrderStatus,
    normalize_pair,
    parse_asset,
    parse_pair,
    parse_side,
    quantize_money,
)

DEFAULT_FEE_RATE = Decimal("0.001")  # %0.1


def _empty_balances() -> dict[str, AssetBalance]:
    return {asset.value: AssetBalance() for asset in CORE_ASSETS}


@dataclass(frozen=True)
class AccountSnapshot:
    """Belirli bir versiyondaki çoklu varlık hesap durumunun kopyası."""

    account_id: UUID
    version: int
    owner: str | None
    currency: str | None
    is_open: bool
    balances: dict[str, AssetBalance]
    orders: dict[UUID, LimitOrder]

    @property
    def balance(self) -> Decimal:
        """Geriye dönük uyumluluk: ana para biriminin kullanılabilir bakiyesi."""
        key = self.currency or Asset.TRY.value
        return self.balances.get(key, AssetBalance()).available


class Account:
    """Çoklu varlık finansal hesap / cüzdan. Durumu yalnızca apply() değiştirir."""

    def __init__(self, account_id: UUID) -> None:
        self.id: UUID = account_id
        self.owner: str | None = None
        self.currency: str | None = None
        self.balances: dict[str, AssetBalance] = _empty_balances()
        self.orders: dict[UUID, LimitOrder] = {}
        self.is_open: bool = False
        self.version: int = 0

    @property
    def balance(self) -> Decimal:
        """Geriye dönük uyumluluk: ana para biriminin kullanılabilir bakiyesi."""
        key = self.currency or Asset.TRY.value
        return self.balances.get(key, AssetBalance()).available

    def get_balance(self, asset: str | Asset) -> AssetBalance:
        key = asset.value if isinstance(asset, Asset) else asset.upper()
        return self.balances.get(key, AssetBalance())

    def available_balance(self, asset: str | Asset) -> Decimal:
        return self.get_balance(asset).available

    def locked_balance(self, asset: str | Asset) -> Decimal:
        return self.get_balance(asset).locked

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
        account.is_open = snapshot.is_open
        account.version = snapshot.version
        account.balances = _empty_balances()
        account.balances.update(snapshot.balances)
        account.orders = dict(snapshot.orders)
        return account

    def to_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            account_id=self.id,
            version=self.version,
            owner=self.owner,
            currency=self.currency,
            is_open=self.is_open,
            balances=dict(self.balances),
            orders=dict(self.orders),
        )

    def apply(self, event: DomainEvent) -> None:
        """Tek bir event'i duruma uygular ve versiyonu artırır."""
        match event:
            case AccountOpened(owner=owner, currency=currency):
                self.owner = owner
                self.currency = currency
                self.is_open = True
                self.balances.setdefault(currency, AssetBalance())
            case MoneyDeposited(amount=amount):
                self._add_available(self.currency or Asset.TRY.value, amount)
            case MoneyWithdrawn(amount=amount):
                self._sub_available(self.currency or Asset.TRY.value, amount)
            case FiatDeposited(asset=asset, amount=amount):
                self._add_available(asset, amount)
            case MarketOrderExecuted(pair=pair, side=side, quantity=quantity, total=total):
                base, quote = parse_pair(pair)
                if side == OrderSide.BUY.value:
                    self._sub_available(quote.value, total)
                    self._add_available(base.value, quantity)
                else:
                    self._sub_available(base.value, quantity)
                    self._add_available(quote.value, total)
            case LimitOrderPlaced(
                order_id=order_id,
                pair=pair,
                side=side,
                quantity=quantity,
                limit_price=limit_price,
                locked_asset=locked_asset,
                locked_amount=locked_amount,
            ):
                self._lock(locked_asset, locked_amount)
                self.orders[order_id] = LimitOrder(
                    order_id=order_id,
                    pair=pair,
                    side=OrderSide(side),
                    price=limit_price,
                    quantity=quantity,
                    filled_quantity=Decimal("0"),
                    locked_asset=Asset(locked_asset),
                    locked_remaining=locked_amount,
                    status=OrderStatus.OPEN,
                )
            case OrderFilled(
                order_id=order_id,
                pair=pair,
                side=side,
                fill_quantity=fill_quantity,
                fill_total=fill_total,
                released_locked=released_locked,
                is_fully_filled=is_fully_filled,
            ):
                base, quote = parse_pair(pair)
                order = self.orders[order_id]
                if side == OrderSide.BUY.value:
                    self._sub_locked(quote.value, released_locked)
                    refund = released_locked - fill_total
                    if refund > 0:
                        self._add_available(quote.value, refund)
                    self._add_available(base.value, fill_quantity)
                else:
                    self._sub_locked(base.value, released_locked)
                    self._add_available(quote.value, fill_total)
                self.orders[order_id] = replace(
                    order,
                    filled_quantity=order.filled_quantity + fill_quantity,
                    locked_remaining=order.locked_remaining - released_locked,
                    status=OrderStatus.FILLED if is_fully_filled else OrderStatus.PARTIALLY_FILLED,
                )
            case OrderCancelled(
                order_id=order_id,
                released_asset=released_asset,
                released_amount=released_amount,
            ):
                self._unlock(released_asset, released_amount)
                order = self.orders[order_id]
                self.orders[order_id] = replace(
                    order,
                    locked_remaining=Decimal("0"),
                    status=OrderStatus.CANCELLED,
                )
            case FeeCharged(asset=asset, amount=amount):
                self._sub_available(asset, amount)
            case _:
                raise TypeError(f"Bilinmeyen event: {type(event).__name__}")
        self.version += 1

    # --- Mevcut hesap komutları ---

    def open(self, owner: str, currency: str) -> list[DomainEvent]:
        """Hesabı açan event'i üretir."""
        if self.is_open:
            raise AccountAlreadyExists(f"Hesap zaten açık: {self.id}")
        return [AccountOpened(account_id=self.id, owner=owner, currency=currency)]

    def deposit(self, amount: Decimal, description: str = "") -> list[DomainEvent]:
        """Ana para biriminde para yatırma event'ini üretir."""
        self._ensure_open()
        _ensure_positive(amount)
        return [MoneyDeposited(account_id=self.id, amount=amount, description=description)]

    def withdraw(self, amount: Decimal, description: str = "") -> list[DomainEvent]:
        """Ana para biriminde para çekme event'ini üretir; kullanılabilir bakiye negatife düşemez."""
        self._ensure_open()
        _ensure_positive(amount)
        if amount > self.balance:
            raise InsufficientFunds(f"Yetersiz bakiye: {self.balance} < {amount}")
        return [MoneyWithdrawn(account_id=self.id, amount=amount, description=description)]

    # --- Çoklu varlık ve borsa komutları ---

    def deposit_fiat(
        self, asset: str | Asset, amount: Decimal, reference: str = ""
    ) -> list[DomainEvent]:
        """Belirtilen varlığa (TRY/USDT/BTC/ETH) bakiye yatırma event'i üretir."""
        self._ensure_open()
        parsed_asset = parse_asset(asset)
        _ensure_positive(amount)
        return [
            FiatDeposited(
                account_id=self.id,
                asset=parsed_asset.value,
                amount=amount,
                reference=reference,
            )
        ]

    def execute_market_order(
        self,
        order_id: UUID,
        pair: str,
        side: str | OrderSide,
        quantity: Decimal,
        price: Decimal,
        price_source: str,
        fee_rate: Decimal = DEFAULT_FEE_RATE,
    ) -> list[DomainEvent]:
        """Piyasa emri ve ayrı komisyon kesintisi event'lerini üretir."""
        self._ensure_open()
        norm_pair = normalize_pair(pair)
        base, quote = parse_pair(norm_pair)
        parsed_side = parse_side(side)
        _ensure_positive(quantity)
        _ensure_positive(price, InvalidOrderPrice)
        _ensure_fee_rate(fee_rate)

        total = quantize_money(quantity * price, quote)
        if total <= 0:
            raise InvalidAmount(f"İşlem toplamı sıfırdan büyük olmalıdır: {total}")

        if parsed_side is OrderSide.BUY:
            available_quote = self.available_balance(quote)
            if total > available_quote:
                raise InsufficientFunds(
                    f"Yetersiz {quote.value} bakiyesi: {available_quote} < {total}"
                )
            fee_asset = base
            fee_amount = quantize_money(quantity * fee_rate, base)
        else:
            available_base = self.available_balance(base)
            if quantity > available_base:
                raise InsufficientFunds(
                    f"Yetersiz {base.value} bakiyesi: {available_base} < {quantity}"
                )
            fee_asset = quote
            fee_amount = quantize_money(total * fee_rate, quote)

        events: list[DomainEvent] = [
            MarketOrderExecuted(
                account_id=self.id,
                order_id=order_id,
                pair=norm_pair,
                side=parsed_side.value,
                quantity=quantity,
                price=price,
                total=total,
                price_source=price_source,
            )
        ]
        if fee_amount > 0:
            events.append(
                FeeCharged(
                    account_id=self.id,
                    order_id=order_id,
                    asset=fee_asset.value,
                    amount=fee_amount,
                    fee_rate=fee_rate,
                    reason="MARKET_ORDER",
                )
            )
        return events

    def place_limit_order(
        self,
        order_id: UUID,
        pair: str,
        side: str | OrderSide,
        quantity: Decimal,
        limit_price: Decimal,
    ) -> list[DomainEvent]:
        """Limit emri açma ve ilgili bakiyeyi kilitleme event'ini üretir."""
        self._ensure_open()
        norm_pair = normalize_pair(pair)
        base, quote = parse_pair(norm_pair)
        parsed_side = parse_side(side)
        _ensure_positive(quantity)
        _ensure_positive(limit_price, InvalidOrderPrice)

        if parsed_side is OrderSide.BUY:
            locked_asset = quote
            locked_amount = quantize_money(quantity * limit_price, quote)
            if locked_amount <= 0:
                raise InvalidAmount(f"Kilitlenecek tutar sıfırdan büyük olmalıdır: {locked_amount}")
        else:
            locked_asset = base
            locked_amount = quantity

        available = self.available_balance(locked_asset)
        if locked_amount > available:
            raise InsufficientFunds(
                f"Yetersiz {locked_asset.value} bakiyesi: {available} < {locked_amount}"
            )

        return [
            LimitOrderPlaced(
                account_id=self.id,
                order_id=order_id,
                pair=norm_pair,
                side=parsed_side.value,
                quantity=quantity,
                limit_price=limit_price,
                locked_asset=locked_asset.value,
                locked_amount=locked_amount,
            )
        ]

    def fill_order(
        self,
        order_id: UUID,
        fill_quantity: Decimal,
        execution_price: Decimal,
        fee_rate: Decimal = DEFAULT_FEE_RATE,
    ) -> list[DomainEvent]:
        """Açık limit emrini kısmen veya tamamen eşleştirir ve komisyon event'i üretir."""
        self._ensure_open()
        order = self._get_active_order(order_id)
        _ensure_positive(fill_quantity, InvalidFillQuantity)
        _ensure_positive(execution_price, InvalidOrderPrice)
        _ensure_fee_rate(fee_rate)

        if fill_quantity > order.remaining_quantity:
            raise InvalidFillQuantity(
                f"Eşleşme miktarı kalan miktarı aşıyor: {fill_quantity} > {order.remaining_quantity}"
            )
        if order.side is OrderSide.BUY and execution_price > order.price:
            raise InvalidOrderPrice(
                f"Alış limit emri limit fiyatın üstünde eşleşemez: {execution_price} > {order.price}"
            )
        if order.side is OrderSide.SELL and execution_price < order.price:
            raise InvalidOrderPrice(
                f"Satış limit emri limit fiyatın altında eşleşemez: {execution_price} < {order.price}"
            )

        base, quote = parse_pair(order.pair)
        remaining_after = order.remaining_quantity - fill_quantity
        is_fully_filled = remaining_after == Decimal("0")
        fill_total = quantize_money(fill_quantity * execution_price, quote)

        if is_fully_filled:
            released_locked = order.locked_remaining
        elif order.side is OrderSide.BUY:
            released_locked = min(
                order.locked_remaining, quantize_money(fill_quantity * order.price, quote)
            )
        else:
            released_locked = fill_quantity

        if order.side is OrderSide.BUY and fill_total > released_locked:
            fill_total = released_locked

        if order.side is OrderSide.BUY:
            fee_asset = base
            fee_amount = quantize_money(fill_quantity * fee_rate, base)
        else:
            fee_asset = quote
            fee_amount = quantize_money(fill_total * fee_rate, quote)

        events: list[DomainEvent] = [
            OrderFilled(
                account_id=self.id,
                order_id=order.order_id,
                pair=order.pair,
                side=order.side.value,
                fill_quantity=fill_quantity,
                execution_price=execution_price,
                fill_total=fill_total,
                released_locked=released_locked,
                remaining_quantity=remaining_after,
                is_fully_filled=is_fully_filled,
            )
        ]
        if fee_amount > 0:
            events.append(
                FeeCharged(
                    account_id=self.id,
                    order_id=order.order_id,
                    asset=fee_asset.value,
                    amount=fee_amount,
                    fee_rate=fee_rate,
                    reason="LIMIT_ORDER_FILL",
                )
            )
        return events

    def cancel_order(self, order_id: UUID, reason: str = "USER_REQUESTED") -> list[DomainEvent]:
        """Açık/kısmi limit emrini iptal eder ve kalan kilitli bakiyeyi serbest bırakır."""
        self._ensure_open()
        order = self._get_active_order(order_id)
        return [
            OrderCancelled(
                account_id=self.id,
                order_id=order.order_id,
                pair=order.pair,
                released_asset=order.locked_asset.value,
                released_amount=order.locked_remaining,
                reason=reason,
            )
        ]

    # --- İç durum güncelleme yardımcıları (yalnızca apply() çağırır) ---

    def _add_available(self, asset: str, amount: Decimal) -> None:
        current = self.balances.get(asset, AssetBalance())
        self.balances[asset] = AssetBalance(available=current.available + amount, locked=current.locked)

    def _sub_available(self, asset: str, amount: Decimal) -> None:
        current = self.balances.get(asset, AssetBalance())
        new_available = current.available - amount
        if new_available < 0:
            raise InsufficientFunds(f"Yetersiz {asset} bakiyesi: {current.available} < {amount}")
        self.balances[asset] = AssetBalance(available=new_available, locked=current.locked)

    def _lock(self, asset: str, amount: Decimal) -> None:
        current = self.balances.get(asset, AssetBalance())
        new_available = current.available - amount
        if new_available < 0:
            raise InsufficientFunds(f"Kilitlemek için yetersiz {asset} bakiyesi: {current.available} < {amount}")
        self.balances[asset] = AssetBalance(available=new_available, locked=current.locked + amount)

    def _unlock(self, asset: str, amount: Decimal) -> None:
        current = self.balances.get(asset, AssetBalance())
        new_locked = current.locked - amount
        if new_locked < 0:
            raise InsufficientFunds(f"Kilitli {asset} bakiyesi yetersiz: {current.locked} < {amount}")
        self.balances[asset] = AssetBalance(available=current.available + amount, locked=new_locked)

    def _sub_locked(self, asset: str, amount: Decimal) -> None:
        current = self.balances.get(asset, AssetBalance())
        new_locked = current.locked - amount
        if new_locked < 0:
            raise InsufficientFunds(f"Kilitli {asset} bakiyesi yetersiz: {current.locked} < {amount}")
        self.balances[asset] = AssetBalance(available=current.available, locked=new_locked)

    def _ensure_open(self) -> None:
        if not self.is_open:
            raise AccountNotFound(f"Hesap bulunamadı: {self.id}")

    def _get_active_order(self, order_id: UUID) -> LimitOrder:
        order = self.orders.get(order_id)
        if order is None:
            raise OrderNotFound(f"Emir bulunamadı: {order_id}")
        if order.status not in (OrderStatus.OPEN, OrderStatus.PARTIALLY_FILLED):
            raise OrderNotActive(f"Emir aktif değil ({order.status.value}): {order_id}")
        return order


def _ensure_positive(amount: Decimal, error_cls: type[Exception] = InvalidAmount) -> None:
    if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
        raise error_cls(f"Geçersiz tutar/miktar: {amount!r}")


def _ensure_fee_rate(fee_rate: Decimal) -> None:
    if not isinstance(fee_rate, Decimal) or not fee_rate.is_finite() or fee_rate < 0 or fee_rate >= 1:
        raise InvalidAmount(f"Geçersiz komisyon oranı: {fee_rate!r}")
