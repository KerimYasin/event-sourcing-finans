"""PostgreSQL tabanlı snapshot deposu (yalnızca INSERT, v2 çoklu varlık şeması)."""

from decimal import Decimal
from uuid import UUID

from psycopg.types.json import Jsonb

from app.domain.account import AccountSnapshot
from app.domain.models import Asset, AssetBalance, LimitOrder, OrderSide, OrderStatus
from app.infrastructure.db import connect

SNAPSHOT_SCHEMA_VERSION = 2


class PostgresSnapshotStore:
    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    def save(self, snapshot: AccountSnapshot) -> None:
        state = {
            "schema_version": SNAPSHOT_SCHEMA_VERSION,
            "owner": snapshot.owner,
            "currency": snapshot.currency,
            "is_open": snapshot.is_open,
            "balances": {
                asset: {
                    "available": str(bal.available),
                    "locked": str(bal.locked),
                }
                for asset, bal in snapshot.balances.items()
            },
            "orders": {
                str(order_id): {
                    "order_id": str(order.order_id),
                    "pair": order.pair,
                    "side": order.side.value,
                    "price": str(order.price),
                    "quantity": str(order.quantity),
                    "filled_quantity": str(order.filled_quantity),
                    "locked_asset": order.locked_asset.value,
                    "locked_remaining": str(order.locked_remaining),
                    "status": order.status.value,
                }
                for order_id, order in snapshot.orders.items()
            },
        }
        with connect(self._database_url) as conn:
            conn.execute(
                "INSERT INTO snapshots (aggregate_id, version, state) VALUES (%s, %s, %s)"
                " ON CONFLICT DO NOTHING",
                (snapshot.account_id, snapshot.version, Jsonb(state)),
            )

    def load_latest(self, aggregate_id: UUID) -> AccountSnapshot | None:
        with connect(self._database_url) as conn:
            row = conn.execute(
                "SELECT version, state FROM snapshots WHERE aggregate_id = %s"
                " ORDER BY version DESC LIMIT 1",
                (aggregate_id,),
            ).fetchone()
        if row is None:
            return None
        version, state = row
        if state.get("schema_version") != SNAPSHOT_SCHEMA_VERSION:
            # Eski v1 snapshot'lar yok sayılır; sistem event store'dan güvenli tam replay yapar.
            return None

        balances = {
            asset: AssetBalance(
                available=Decimal(str(entry["available"])),
                locked=Decimal(str(entry["locked"])),
            )
            for asset, entry in state.get("balances", {}).items()
        }
        orders = {
            UUID(order_id): LimitOrder(
                order_id=UUID(entry["order_id"]),
                pair=entry["pair"],
                side=OrderSide(entry["side"]),
                price=Decimal(str(entry["price"])),
                quantity=Decimal(str(entry["quantity"])),
                filled_quantity=Decimal(str(entry["filled_quantity"])),
                locked_asset=Asset(entry["locked_asset"]),
                locked_remaining=Decimal(str(entry["locked_remaining"])),
                status=OrderStatus(entry["status"]),
            )
            for order_id, entry in state.get("orders", {}).items()
        }
        return AccountSnapshot(
            account_id=aggregate_id,
            version=version,
            owner=state["owner"],
            currency=state["currency"],
            is_open=state["is_open"],
            balances=balances,
            orders=orders,
        )
