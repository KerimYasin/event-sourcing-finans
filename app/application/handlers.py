"""Komut işleyiciler ve sorgular: yükle -> kur -> komutu çalıştır -> kaydet."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from app.application.commands import (
    CancelOrder,
    Deposit,
    DepositFiat,
    ExecuteMarketOrder,
    FillOrder,
    MatchOpenOrders,
    OpenAccount,
    PlaceLimitOrder,
    Withdraw,
)
from app.application.ports import EventStore, PriceFeed, PriceQuote, SnapshotStore, StoredEvent
from app.domain.account import DEFAULT_FEE_RATE, Account
from app.domain.errors import AccountNotFound, OrderNotFound, PriceUnavailable
from app.domain.events import DomainEvent
from app.domain.models import AssetBalance, OrderSide, OrderStatus, normalize_pair

SNAPSHOT_EVERY = 50


@dataclass(frozen=True)
class CommandResult:
    """Bir komutun sonucunda güncellenen hesap durumu ve kaydedilen event'ler."""

    account: Account
    events: list[StoredEvent]


@dataclass(frozen=True)
class ReplayStep:
    """Tek bir event uygulandıktan sonraki çoklu varlık bakiye görüntüsü."""

    version: int
    event_id: UUID
    event_type: str
    occurred_at: datetime
    event: DomainEvent
    balances: dict[str, AssetBalance]


class AccountHandlers:
    """Account aggregate'i için komut ve sorgu işleyicileri."""

    def __init__(
        self,
        store: EventStore,
        snapshots: SnapshotStore | None = None,
        snapshot_every: int = SNAPSHOT_EVERY,
        price_feed: PriceFeed | None = None,
        fee_rate: Decimal = DEFAULT_FEE_RATE,
    ) -> None:
        self._store = store
        self._snapshots = snapshots
        self._snapshot_every = snapshot_every
        self._price_feed = price_feed
        self._fee_rate = fee_rate

    # --- Mevcut hesap komutları ---

    def open_account(self, command: OpenAccount) -> Account:
        account = self._load(command.account_id)
        return self._save(account, account.open(command.owner, command.currency))

    def deposit(self, command: Deposit) -> Account:
        account = self._load(command.account_id)
        return self._save(account, account.deposit(command.amount, command.description))

    def withdraw(self, command: Withdraw) -> Account:
        account = self._load(command.account_id)
        return self._save(account, account.withdraw(command.amount, command.description))

    # --- Yeni borsa ve çoklu varlık komutları ---

    def deposit_fiat(self, command: DepositFiat) -> CommandResult:
        account = self._load(command.account_id)
        events = account.deposit_fiat(command.asset, command.amount, command.reference)
        return self._save_with_events(account, events)

    def execute_market_order(self, command: ExecuteMarketOrder) -> CommandResult:
        account = self._load(command.account_id)
        norm_pair = normalize_pair(command.pair)
        quote = self._require_price_feed().get_price(norm_pair)
        events = account.execute_market_order(
            order_id=command.order_id,
            pair=norm_pair,
            side=command.side,
            quantity=command.quantity,
            price=quote.price,
            price_source=quote.source,
            fee_rate=self._fee_rate,
        )
        return self._save_with_events(account, events)

    def place_limit_order(self, command: PlaceLimitOrder) -> CommandResult:
        account = self._load(command.account_id)
        events = account.place_limit_order(
            order_id=command.order_id,
            pair=command.pair,
            side=command.side,
            quantity=command.quantity,
            limit_price=command.limit_price,
        )
        return self._save_with_events(account, events)

    def fill_order(self, command: FillOrder) -> CommandResult:
        account = self._load(command.account_id)
        order = account.orders.get(command.order_id)
        if order is None:
            if not account.is_open:
                raise AccountNotFound(f"Hesap bulunamadı: {command.account_id}")
            raise OrderNotFound(f"Emir bulunamadı: {command.order_id}")

        fill_qty = command.fill_quantity if command.fill_quantity is not None else order.remaining_quantity
        if command.execution_price is not None:
            exec_price = command.execution_price
        else:
            exec_price = self._require_price_feed().get_price(order.pair).price

        events = account.fill_order(
            order_id=command.order_id,
            fill_quantity=fill_qty,
            execution_price=exec_price,
            fee_rate=self._fee_rate,
        )
        return self._save_with_events(account, events)

    def cancel_order(self, command: CancelOrder) -> CommandResult:
        account = self._load(command.account_id)
        events = account.cancel_order(command.order_id, command.reason)
        return self._save_with_events(account, events)

    def match_open_orders(self, command: MatchOpenOrders) -> CommandResult:
        """Açık limit emirlerini güncel piyasa fiyatına göre otomatik eşleştirir."""
        account = self._load(command.account_id)
        if not account.is_open:
            raise AccountNotFound(f"Hesap bulunamadı: {command.account_id}")

        active_orders = [
            order
            for order in account.orders.values()
            if order.status in (OrderStatus.OPEN, OrderStatus.PARTIALLY_FILLED)
        ]
        if not active_orders:
            return CommandResult(account=account, events=[])

        feed = self._require_price_feed()
        unique_pairs = list({order.pair for order in active_orders})
        quotes: dict[str, PriceQuote] = feed.get_prices(unique_pairs)

        # Komut doğrulaması sırasında asıl aggregate'i mutasyona uğratmamak için kopya üzerinde değerlendir.
        shadow = Account.from_snapshot(account.to_snapshot())
        produced: list[DomainEvent] = []
        for order in active_orders:
            quote = quotes.get(order.pair)
            if quote is None:
                continue
            can_match = (
                (order.side is OrderSide.BUY and quote.price <= order.price)
                or (order.side is OrderSide.SELL and quote.price >= order.price)
            )
            if not can_match:
                continue
            order_events = shadow.fill_order(
                order_id=order.order_id,
                fill_quantity=order.remaining_quantity,
                execution_price=quote.price,
                fee_rate=self._fee_rate,
            )
            for event in order_events:
                shadow.apply(event)
            produced.extend(order_events)

        if not produced:
            return CommandResult(account=account, events=[])
        return self._save_with_events(account, produced)

    # --- Sorgular ve Time-Travel / Replay ---

    def get_account(
        self,
        account_id: UUID,
        as_of: datetime | None = None,
        up_to_version: int | None = None,
    ) -> Account:
        """Hesabı (isteğe bağlı olarak as_of anı veya up_to_version versiyonundaki haliyle) döndürür."""
        if up_to_version is not None and up_to_version < 1:
            raise AccountNotFound(f"Geçersiz versiyon ({up_to_version}): {account_id}")
        account = self._load(account_id, as_of=as_of, up_to_version=up_to_version)
        if not account.is_open:
            raise AccountNotFound(f"Hesap bulunamadı: {account_id}")
        return account

    def list_accounts(self) -> list[Account]:
        """Event store'da kayıtlı tüm hesapları replay ederek listeler."""
        accounts: list[Account] = []
        for account_id in self._store.list_account_ids():
            account = self._load(account_id)
            if account.is_open:
                accounts.append(account)
        return accounts

    def get_history(
        self,
        account_id: UUID,
        as_of: datetime | None = None,
        up_to_version: int | None = None,
    ) -> list[StoredEvent]:
        history = self._store.load(account_id, as_of=as_of, up_to_version=up_to_version)
        if not history:
            raise AccountNotFound(f"Hesap bulunamadı: {account_id}")
        return history

    def replay_timeline(
        self,
        account_id: UUID,
        as_of: datetime | None = None,
        up_to_version: int | None = None,
    ) -> list[ReplayStep]:
        """Olayları baştan oynatıp her adım sonundaki tüm varlık bakiyelerini döndürür."""
        if up_to_version is not None and up_to_version < 1:
            raise AccountNotFound(f"Geçersiz versiyon ({up_to_version}): {account_id}")
        stored = self._store.load(account_id, as_of=as_of, up_to_version=up_to_version)
        if not stored:
            raise AccountNotFound(f"Hesap bulunamadı: {account_id}")

        account = Account(account_id)
        steps: list[ReplayStep] = []
        for item in stored:
            account.apply(item.event)
            steps.append(
                ReplayStep(
                    version=item.version,
                    event_id=item.event_id,
                    event_type=type(item.event).__name__,
                    occurred_at=item.occurred_at,
                    event=item.event,
                    balances=dict(account.balances),
                )
            )
        return steps

    # --- İç yardımcılar ---

    def _require_price_feed(self) -> PriceFeed:
        if self._price_feed is None:
            raise PriceUnavailable("Fiyat servisi yapılandırılmamış.")
        return self._price_feed

    def _load(
        self,
        account_id: UUID,
        as_of: datetime | None = None,
        up_to_version: int | None = None,
    ) -> Account:
        """Güncel okumada varsa snapshot'tan, time-travel'da her zaman baştan replay eder."""
        is_time_travel = as_of is not None or up_to_version is not None
        snapshot = None
        if self._snapshots is not None and not is_time_travel:
            snapshot = self._snapshots.load_latest(account_id)
        if snapshot is None:
            stored = self._store.load(
                account_id, as_of=as_of, up_to_version=up_to_version
            )
            return Account.from_history(account_id, (s.event for s in stored))
        account = Account.from_snapshot(snapshot)
        for stored_event in self._store.load(account_id, after_version=snapshot.version):
            account.apply(stored_event.event)
        return account

    def _save(self, account: Account, events: list[DomainEvent]) -> Account:
        return self._save_with_events(account, events).account

    def _save_with_events(self, account: Account, events: list[DomainEvent]) -> CommandResult:
        previous_version = account.version
        stored = self._store.append(account.id, events, expected_version=previous_version)
        for event in events:
            account.apply(event)
        if self._should_snapshot(previous_version, account.version):
            assert self._snapshots is not None
            self._snapshots.save(account.to_snapshot())
        return CommandResult(account=account, events=stored)

    def _should_snapshot(self, previous_version: int, new_version: int) -> bool:
        every = self._snapshot_every
        return self._snapshots is not None and new_version // every > previous_version // every
