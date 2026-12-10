"""PostgreSQL tabanlı append-only event store."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID, uuid4

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from app.domain.errors import ConcurrencyError
from app.domain.events import DomainEvent, StoredEvent
from app.infrastructure.db import connect
from app.infrastructure.mapper import from_record, to_record

_INSERT = """
    INSERT INTO events (event_id, aggregate_id, version, event_type, payload)
    VALUES (%s, %s, %s, %s, %s)
    RETURNING occurred_at
"""

_SELECT = """
    SELECT event_id, version, event_type, payload, occurred_at
    FROM events
    WHERE aggregate_id = %s
      AND version > %s
      AND (%s::int IS NULL OR version <= %s::int)
      AND (%s::timestamptz IS NULL OR occurred_at <= %s::timestamptz)
    ORDER BY version
"""

_LIST_ACCOUNTS = """
    SELECT aggregate_id
    FROM events
    WHERE event_type = 'AccountOpened'
    ORDER BY id DESC
"""


class PostgresEventStore:
    """Event'leri `events` tablosuna yalnızca INSERT ile yazar."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    def append(
        self, aggregate_id: UUID, events: Sequence[DomainEvent], expected_version: int
    ) -> list[StoredEvent]:
        with connect(self._database_url) as conn:
            current = conn.execute(
                "SELECT COALESCE(MAX(version), 0) FROM events WHERE aggregate_id = %s",
                (aggregate_id,),
            ).fetchone()[0]
            if current != expected_version:
                raise ConcurrencyError(f"Beklenen versiyon {expected_version}, mevcut {current}")
            try:
                return [
                    self._insert(conn, aggregate_id, version, event)
                    for version, event in enumerate(events, start=expected_version + 1)
                ]
            except UniqueViolation as exc:
                raise ConcurrencyError(f"Versiyon çakışması: {aggregate_id}") from exc

    def load(
        self,
        aggregate_id: UUID,
        as_of: datetime | None = None,
        after_version: int = 0,
        up_to_version: int | None = None,
    ) -> list[StoredEvent]:
        with connect(self._database_url) as conn:
            rows = conn.execute(
                _SELECT,
                (aggregate_id, after_version, up_to_version, up_to_version, as_of, as_of),
            ).fetchall()
        return [
            StoredEvent(from_record(event_type, payload), version, event_id, occurred_at)
            for event_id, version, event_type, payload, occurred_at in rows
        ]

    def list_account_ids(self) -> list[UUID]:
        with connect(self._database_url) as conn:
            rows = conn.execute(_LIST_ACCOUNTS).fetchall()
        return [row[0] for row in rows]

    @staticmethod
    def _insert(conn, aggregate_id: UUID, version: int, event: DomainEvent) -> StoredEvent:
        event_id = uuid4()
        event_type, payload = to_record(event)
        occurred_at = conn.execute(
            _INSERT, (event_id, aggregate_id, version, event_type, Jsonb(payload))
        ).fetchone()[0]
        return StoredEvent(event, version, event_id, occurred_at)
