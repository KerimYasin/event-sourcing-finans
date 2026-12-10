from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from app.application.commands import Deposit
from app.application.handlers import AccountHandlers
from app.domain.account import Account, AccountSnapshot
from app.domain.events import StoredEvent
from app.infrastructure.in_memory import InMemoryEventStore, InMemorySnapshotStore
from tests.snapshot_helpers import TOTAL_EVENTS, run_operations


class RecordingEventStore(InMemoryEventStore):
    """load() çağrılarındaki after_version değerlerini kaydeder."""

    def __init__(self) -> None:
        super().__init__()
        self.after_versions: list[int] = []

    def load(
        self,
        aggregate_id: UUID,
        as_of: datetime | None = None,
        after_version: int = 0,
        up_to_version: int | None = None,
    ) -> list[StoredEvent]:
        self.after_versions.append(after_version)
        return super().load(aggregate_id, as_of, after_version, up_to_version)


def test_snapshot_and_full_replay_give_same_state() -> None:
    store = InMemoryEventStore()
    snapshots = InMemorySnapshotStore()
    account_id = uuid4()
    run_operations(AccountHandlers(store, snapshots), account_id)

    with_snapshot = AccountHandlers(store, snapshots).get_account(account_id)
    without_snapshot = AccountHandlers(store).get_account(account_id)

    assert with_snapshot.version == without_snapshot.version == TOTAL_EVENTS
    assert with_snapshot.balance == without_snapshot.balance
    assert snapshots.load_latest(account_id).version == 100


def test_snapshot_taken_every_50_events() -> None:
    store = InMemoryEventStore()
    snapshots = InMemorySnapshotStore()
    account_id = uuid4()
    run_operations(AccountHandlers(store, snapshots), account_id)

    saved = snapshots._snapshots[account_id]
    assert [s.version for s in saved] == [50, 100]


def test_load_reads_only_events_after_snapshot() -> None:
    store = RecordingEventStore()
    snapshots = InMemorySnapshotStore()
    account_id = uuid4()
    run_operations(AccountHandlers(store, snapshots), account_id)
    store.after_versions.clear()

    AccountHandlers(store, snapshots).get_account(account_id)

    assert store.after_versions == [100]


def test_commands_after_snapshot_keep_correct_version() -> None:
    store = InMemoryEventStore()
    snapshots = InMemorySnapshotStore()
    account_id = uuid4()
    handlers = AccountHandlers(store, snapshots)
    run_operations(handlers, account_id)

    account = handlers.deposit(Deposit(account_id, Decimal("1")))

    assert account.version == TOTAL_EVENTS + 1
    assert account.balance == AccountHandlers(store).get_account(account_id).balance


def test_as_of_ignores_snapshot() -> None:
    store = InMemoryEventStore()
    snapshots = InMemorySnapshotStore()
    account_id = uuid4()
    run_operations(AccountHandlers(store, snapshots), account_id)
    tenth_event_at = store.load(account_id)[9].occurred_at

    account = AccountHandlers(store, snapshots).get_account(account_id, as_of=tenth_event_at)

    assert account.version == 10


def test_snapshot_round_trip_on_aggregate() -> None:
    account = Account(uuid4())
    account.apply(account.open("Kerim", "TRY")[0])
    account.apply(account.deposit(Decimal("5.50"))[0])

    snapshot = account.to_snapshot()
    restored = Account.from_snapshot(snapshot)

    assert isinstance(snapshot, AccountSnapshot)
    assert snapshot.account_id == account.id
    assert snapshot.version == 2
    assert snapshot.owner == "Kerim"
    assert snapshot.currency == "TRY"
    assert snapshot.balance == Decimal("5.50")
    assert snapshot.is_open is True
    assert restored.to_snapshot() == snapshot
