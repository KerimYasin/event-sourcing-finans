"""Domain event'lerini JSON payload'a ve geri çevirir."""

from dataclasses import fields
from decimal import Decimal
from typing import Any, get_type_hints
from uuid import UUID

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

EVENT_TYPES: dict[str, type] = {
    cls.__name__: cls
    for cls in (
        AccountOpened,
        MoneyDeposited,
        MoneyWithdrawn,
        FiatDeposited,
        MarketOrderExecuted,
        LimitOrderPlaced,
        OrderFilled,
        OrderCancelled,
        FeeCharged,
    )
}


def to_record(event: DomainEvent) -> tuple[str, dict[str, Any]]:
    """Event'i (event_type, payload) çiftine çevirir. Decimal ve UUID string olarak saklanır."""
    payload: dict[str, Any] = {}
    for field in fields(event):
        value = getattr(event, field.name)
        payload[field.name] = str(value) if isinstance(value, (Decimal, UUID)) else value
    return type(event).__name__, payload


def from_record(event_type: str, payload: dict[str, Any]) -> DomainEvent:
    """(event_type, payload) çiftinden event nesnesini kurar."""
    cls = EVENT_TYPES[event_type]
    hints = get_type_hints(cls)
    kwargs = {name: _convert(hints[name], value) for name, value in payload.items()}
    return cls(**kwargs)


def _convert(type_: type, value: Any) -> Any:
    if type_ is Decimal:
        return Decimal(str(value))
    if type_ is UUID:
        return UUID(value)
    if type_ is bool:
        return bool(value)
    return value
