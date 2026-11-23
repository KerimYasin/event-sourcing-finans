"""Hesap uç noktaları."""

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, status

from app.api.schemas import (
    AccountResponse,
    BalanceResponse,
    EventResponse,
    MoneyRequest,
    OpenAccountRequest,
)
from app.application.commands import Deposit, OpenAccount, Withdraw
from app.application.handlers import AccountHandlers
from app.application.ports import EventStore, SnapshotStore
from app.domain.account import Account

router = APIRouter(prefix="/accounts", tags=["accounts"])


def get_event_store(request: Request) -> EventStore:
    """Uygulama açılışında seçilen event store'u döndürür."""
    return request.app.state.event_store


def get_snapshot_store(request: Request) -> SnapshotStore | None:
    """Snapshot store yapılandırılmamışsa (ör. testlerde) None döner."""
    return getattr(request.app.state, "snapshot_store", None)


def get_handlers(
    store: Annotated[EventStore, Depends(get_event_store)],
    snapshots: Annotated[SnapshotStore | None, Depends(get_snapshot_store)],
) -> AccountHandlers:
    return AccountHandlers(store, snapshots)


Handlers = Annotated[AccountHandlers, Depends(get_handlers)]


def _to_response(account: Account) -> AccountResponse:
    return AccountResponse(
        account_id=account.id,
        owner=account.owner or "",
        currency=account.currency or "",
        balance=account.balance,
        version=account.version,
    )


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


@router.get("/{account_id}/balance")
def get_balance(
    account_id: UUID,
    handlers: Handlers,
    as_of: Annotated[
        datetime | None,
        Query(description="Bu andaki bakiye (ISO 8601). Saat dilimi yoksa UTC kabul edilir."),
    ] = None,
) -> BalanceResponse:
    if as_of is not None and as_of.tzinfo is None:
        as_of = as_of.replace(tzinfo=UTC)
    account = handlers.get_account(account_id, as_of)
    return BalanceResponse(
        account_id=account.id,
        balance=account.balance,
        currency=account.currency or "",
        version=account.version,
        as_of=as_of,
    )


@router.get("/{account_id}/events")
def get_events(account_id: UUID, handlers: Handlers) -> list[EventResponse]:
    return [
        EventResponse(
            event_id=stored.event_id,
            version=stored.version,
            event_type=type(stored.event).__name__,
            occurred_at=stored.occurred_at,
            data=asdict(stored.event),
        )
        for stored in handlers.get_history(account_id)
    ]
