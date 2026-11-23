"""PostgreSQL tabanlı snapshot deposu (yalnızca INSERT)."""

from decimal import Decimal
from uuid import UUID

from psycopg.types.json import Jsonb

from app.domain.account import AccountSnapshot
from app.infrastructure.db import connect


class PostgresSnapshotStore:
    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    def save(self, snapshot: AccountSnapshot) -> None:
        state = {
            "owner": snapshot.owner,
            "currency": snapshot.currency,
            "balance": str(snapshot.balance),
            "is_open": snapshot.is_open,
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
        return AccountSnapshot(
            account_id=aggregate_id,
            version=version,
            owner=state["owner"],
            currency=state["currency"],
            balance=Decimal(state["balance"]),
            is_open=state["is_open"],
        )
