"""Hesap, borsa emirleri, piyasa fiyatları ve time-travel/replay uç noktaları."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Body, Depends, Query, Request, status

from app.api.schemas import (
    AccountResponse,
    AssetBalanceResponse,
    BalanceResponse,
    CancelOrderRequest,
    EventResponse,
    FiatDepositRequest,
    FillOrderRequest,
    LimitOrderRequest,
    MarketOrderRequest,
    MarketPricesResponse,
    MoneyRequest,
    OpenAccountRequest,
    OrderResponse,
    PriceQuoteResponse,
    ReplayResponse,
    ReplayStepResponse,
    TradeCommandResponse,
)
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
from app.application.handlers import AccountHandlers
from app.application.ports import EventStore, PriceFeed, SnapshotStore, StoredEvent
from app.domain.account import Account
from app.domain.models import AssetBalance, LimitOrder, OrderStatus
from app.infrastructure.mapper import to_record
from app.infrastructure.price_feed import create_default_price_feed

router = APIRouter(prefix="/accounts", tags=["accounts"])
market_router = APIRouter(prefix="/market", tags=["market"])


def get_event_store(request: Request) -> EventStore:
    """Uygulama açılışında seçilen event store'u döndürür."""
    return request.app.state.event_store


def get_snapshot_store(request: Request) -> SnapshotStore | None:
    """Snapshot store yapılandırılmamışsa (ör. testlerde) None döner."""
    return getattr(request.app.state, "snapshot_store", None)


def get_price_feed(request: Request) -> PriceFeed:
    """Fiyat servisini döndürür; testlerde lifespan çalışmadıysa varsayılanı kurar."""
    feed = getattr(request.app.state, "price_feed", None)
    if feed is None:
        feed = create_default_price_feed()
        request.app.state.price_feed = feed
    return feed


def get_handlers(
    store: Annotated[EventStore, Depends(get_event_store)],
    snapshots: Annotated[SnapshotStore | None, Depends(get_snapshot_store)],
    price_feed: Annotated[PriceFeed, Depends(get_price_feed)],
) -> AccountHandlers:
    return AccountHandlers(store, snapshots, price_feed=price_feed)


Handlers = Annotated[AccountHandlers, Depends(get_handlers)]
Feed = Annotated[PriceFeed, Depends(get_price_feed)]


def _normalize_as_of(as_of: datetime | None) -> datetime | None:
    if as_of is not None and as_of.tzinfo is None:
        return as_of.replace(tzinfo=UTC)
    return as_of


def _to_balances(balances: dict[str, AssetBalance]) -> dict[str, AssetBalanceResponse]:
    return {
        asset: AssetBalanceResponse(
            available=bal.available,
            locked=bal.locked,
            total=bal.total,
        )
        for asset, bal in balances.items()
    }


def _to_order(order: LimitOrder) -> OrderResponse:
    return OrderResponse(
        order_id=order.order_id,
        pair=order.pair,
        side=order.side.value,
        price=order.price,
        quantity=order.quantity,
        filled_quantity=order.filled_quantity,
        remaining_quantity=order.remaining_quantity,
        locked_asset=order.locked_asset.value,
        locked_remaining=order.locked_remaining,
        status=order.status.value,
    )


def _to_response(account: Account) -> AccountResponse:
    return AccountResponse(
        account_id=account.id,
        owner=account.owner or "",
        currency=account.currency or "",
        balance=account.balance,
        balances=_to_balances(account.balances),
        version=account.version,
    )


def _to_event(stored: StoredEvent) -> EventResponse:
    event_type, payload = to_record(stored.event)
    return EventResponse(
        event_id=stored.event_id,
        version=stored.version,
        event_type=event_type,
        occurred_at=stored.occurred_at,
        data=payload,
    )


# --- Piyasa fiyatları ---


@market_router.get("/prices")
def get_market_prices(
    feed: Feed,
    pairs: Annotated[
        list[str] | None,
        Query(description="Parite listesi (örn. pairs=BTC/TRY&pairs=ETH/TRY). Boşsa varsayılan TRY pariteleri."),
    ] = None,
) -> MarketPricesResponse:
    quotes = feed.get_prices(pairs)
    return MarketPricesResponse(
        prices={
            pair: PriceQuoteResponse(
                pair=q.pair,
                price=q.price,
                source=q.source,
                fetched_at=q.fetched_at,
                is_stale=q.is_stale,
            )
            for pair, q in quotes.items()
        }
    )


# --- Hesap işlemleri ---


@router.get("")
def list_accounts(handlers: Handlers) -> list[AccountResponse]:
    return [_to_response(account) for account in handlers.list_accounts()]


@router.post("", status_code=status.HTTP_201_CREATED)
def open_account(body: OpenAccountRequest, handlers: Handlers) -> AccountResponse:
    account = handlers.open_account(OpenAccount(uuid4(), body.owner, body.currency))
    return _to_response(account)


@router.post("/{account_id}/deposit")
def deposit(account_id: UUID, body: MoneyRequest, handlers: Handlers) -> AccountResponse:
    account = handlers.deposit(Deposit(account_id, body.amount, body.description))
    return _to_response(account)


@router.post("/{account_id}/withdraw")
def withdraw(account_id: UUID, body: MoneyRequest, handlers: Handlers) -> AccountResponse:
    account = handlers.withdraw(Withdraw(account_id, body.amount, body.description))
    return _to_response(account)


@router.post("/{account_id}/fiat/deposit")
def deposit_fiat(
    account_id: UUID, body: FiatDepositRequest, handlers: Handlers
) -> TradeCommandResponse:
    result = handlers.deposit_fiat(
        DepositFiat(account_id, body.asset, body.amount, body.reference)
    )
    return TradeCommandResponse(
        account=_to_response(result.account),
        events=[_to_event(e) for e in result.events],
    )


# --- Borsa emir işlemleri ---


@router.post("/{account_id}/orders/market")
def execute_market_order(
    account_id: UUID, body: MarketOrderRequest, handlers: Handlers
) -> TradeCommandResponse:
    order_id = uuid4()
    result = handlers.execute_market_order(
        ExecuteMarketOrder(account_id, order_id, body.pair, body.side, body.quantity)
    )
    return TradeCommandResponse(
        account=_to_response(result.account),
        events=[_to_event(e) for e in result.events],
    )


@router.post("/{account_id}/orders/limit", status_code=status.HTTP_201_CREATED)
def place_limit_order(
    account_id: UUID, body: LimitOrderRequest, handlers: Handlers
) -> TradeCommandResponse:
    order_id = uuid4()
    result = handlers.place_limit_order(
        PlaceLimitOrder(account_id, order_id, body.pair, body.side, body.quantity, body.limit_price)
    )
    return TradeCommandResponse(
        account=_to_response(result.account),
        order=_to_order(result.account.orders[order_id]),
        events=[_to_event(e) for e in result.events],
    )


@router.get("/{account_id}/orders")
def list_orders(
    account_id: UUID,
    handlers: Handlers,
    order_status: Annotated[
        str | None,
        Query(alias="status", description="Durum filtresi: OPEN, PARTIALLY_FILLED, FILLED, CANCELLED"),
    ] = None,
) -> list[OrderResponse]:
    account = handlers.get_account(account_id)
    orders = list(account.orders.values())
    if order_status is not None:
        wanted = order_status.strip().upper()
        orders = [o for o in orders if o.status.value == wanted]
    return [_to_order(o) for o in orders]


@router.post("/{account_id}/orders/match")
def match_open_orders(account_id: UUID, handlers: Handlers) -> TradeCommandResponse:
    result = handlers.match_open_orders(MatchOpenOrders(account_id))
    return TradeCommandResponse(
        account=_to_response(result.account),
        events=[_to_event(e) for e in result.events],
    )


@router.post("/{account_id}/orders/{order_id}/fill")
def fill_order(
    account_id: UUID,
    order_id: UUID,
    handlers: Handlers,
    body: Annotated[FillOrderRequest | None, Body()] = None,
) -> TradeCommandResponse:
    payload = body or FillOrderRequest()
    result = handlers.fill_order(
        FillOrder(
            account_id=account_id,
            order_id=order_id,
            fill_quantity=payload.fill_quantity,
            execution_price=payload.execution_price,
        )
    )
    return TradeCommandResponse(
        account=_to_response(result.account),
        order=_to_order(result.account.orders[order_id]),
        events=[_to_event(e) for e in result.events],
    )


@router.post("/{account_id}/orders/{order_id}/cancel")
def cancel_order(
    account_id: UUID,
    order_id: UUID,
    handlers: Handlers,
    body: Annotated[CancelOrderRequest | None, Body()] = None,
) -> TradeCommandResponse:
    payload = body or CancelOrderRequest()
    result = handlers.cancel_order(CancelOrder(account_id, order_id, payload.reason))
    return TradeCommandResponse(
        account=_to_response(result.account),
        order=_to_order(result.account.orders[order_id]),
        events=[_to_event(e) for e in result.events],
    )


# --- Bakiye, Replay ve Olay Geçmişi ---


@router.get("/{account_id}/balance")
def get_balance(
    account_id: UUID,
    handlers: Handlers,
    as_of: Annotated[
        datetime | None,
        Query(description="Bu andaki bakiye (ISO 8601). Saat dilimi yoksa UTC kabul edilir."),
    ] = None,
    up_to_version: Annotated[
        int | None,
        Query(ge=1, description="Bu event versiyonuna (indeksine) kadar replay edilmiş bakiye."),
    ] = None,
) -> BalanceResponse:
    norm_as_of = _normalize_as_of(as_of)
    account = handlers.get_account(account_id, as_of=norm_as_of, up_to_version=up_to_version)
    return BalanceResponse(
        account_id=account.id,
        balance=account.balance,
        currency=account.currency or "",
        balances=_to_balances(account.balances),
        version=account.version,
        as_of=norm_as_of,
        up_to_version=up_to_version,
    )


@router.get("/{account_id}/replay")
def replay_account(
    account_id: UUID,
    handlers: Handlers,
    as_of: Annotated[
        datetime | None,
        Query(description="Bu ana kadarki olayları baştan oynatır (ISO 8601)."),
    ] = None,
    up_to_version: Annotated[
        int | None,
        Query(ge=1, description="1'den bu event versiyonuna (indeksine) kadar olayları baştan oynatır."),
    ] = None,
) -> ReplayResponse:
    norm_as_of = _normalize_as_of(as_of)
    steps = handlers.replay_timeline(account_id, as_of=norm_as_of, up_to_version=up_to_version)
    account = handlers.get_account(account_id, as_of=norm_as_of, up_to_version=up_to_version)
    open_orders = [
        _to_order(o)
        for o in account.orders.values()
        if o.status in (OrderStatus.OPEN, OrderStatus.PARTIALLY_FILLED)
    ]
    return ReplayResponse(
        account_id=account.id,
        as_of=norm_as_of,
        up_to_version=up_to_version,
        final_version=account.version,
        final_balances=_to_balances(account.balances),
        open_orders=open_orders,
        steps=[
            ReplayStepResponse(
                version=step.version,
                event_id=step.event_id,
                event_type=step.event_type,
                occurred_at=step.occurred_at,
                data=to_record(step.event)[1],
                balances=_to_balances(step.balances),
            )
            for step in steps
        ],
    )


@router.get("/{account_id}/events")
def get_events(
    account_id: UUID,
    handlers: Handlers,
    as_of: Annotated[
        datetime | None,
        Query(description="Bu ana kadarki olayları listeler (ISO 8601)."),
    ] = None,
    up_to_version: Annotated[
        int | None,
        Query(ge=1, description="Bu event versiyonuna kadarki olayları listeler."),
    ] = None,
) -> list[EventResponse]:
    norm_as_of = _normalize_as_of(as_of)
    return [
        _to_event(stored)
        for stored in handlers.get_history(
            account_id, as_of=norm_as_of, up_to_version=up_to_version
        )
    ]
