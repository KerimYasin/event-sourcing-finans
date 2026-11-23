from uuid import uuid4

import pytest

from app.application.handlers import AccountHandlers
from app.infrastructure.event_store import PostgresEventStore
from app.infrastructure.snapshot_store import PostgresSnapshotStore
from tests.snapshot_helpers import TOTAL_EVENTS, run_operations

pytestmark = pytest.mark.integration


def test_snapshot_and_full_replay_match_on_postgres(
    pg_store: PostgresEventStore, database_url: str
) -> None:
    snapshots = PostgresSnapshotStore(database_url)
    account_id = uuid4()
    run_operations(AccountHandlers(pg_store, snapshots), account_id)

    with_snapshot = AccountHandlers(pg_store, snapshots).get_account(account_id)
    without_snapshot = AccountHandlers(pg_store).get_account(account_id)

    assert with_snapshot.version == without_snapshot.version == TOTAL_EVENTS
    assert with_snapshot.balance == without_snapshot.balance
    latest = snapshots.load_latest(account_id)
    assert latest is not None and latest.version == 100
