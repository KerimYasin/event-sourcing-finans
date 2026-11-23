"""Komut işleyiciler ve sorgular: yükle -> kur -> komutu çalıştır -> kaydet."""

from datetime import datetime
from uuid import UUID

from app.application.commands import Deposit, OpenAccount, Withdraw
from app.application.ports import EventStore, SnapshotStore, StoredEvent
from app.domain.account import Account
from app.domain.errors import AccountNotFound
from app.domain.events import DomainEvent

SNAPSHOT_EVERY = 50


class AccountHandlers:
    """Account aggregate'i için komut ve sorgu işleyicileri."""

    def __init__(
        self,
        store: EventStore,
        snapshots: SnapshotStore | None = None,
        snapshot_every: int = SNAPSHOT_EVERY,
    ) -> None:
        self._store = store
        self._snapshots = snapshots
        self._snapshot_every = snapshot_every

    def open_account(self, command: OpenAccount) -> Account:
        account = self._load(command.account_id)
        return self._save(account, account.open(command.owner, command.currency))

    def deposit(self, command: Deposit) -> Account:
        account = self._load(command.account_id)
        return self._save(account, account.deposit(command.amount, command.description))

    def withdraw(self, command: Withdraw) -> Account:
        account = self._load(command.account_id)
        return self._save(account, account.withdraw(command.amount, command.description))

    def get_account(self, account_id: UUID, as_of: datetime | None = None) -> Account:
        """Hesabı (isteğe bağlı olarak as_of anındaki haliyle) döndürür."""
        account = self._load(account_id, as_of)
        if not account.is_open:
            raise AccountNotFound(f"Hesap bulunamadı: {account_id}")
        return account

    def get_history(self, account_id: UUID) -> list[StoredEvent]:
        history = self._store.load(account_id)
        if not history:
            raise AccountNotFound(f"Hesap bulunamadı: {account_id}")
        return history

    def _load(self, account_id: UUID, as_of: datetime | None = None) -> Account:
        """Varsa son snapshot'tan, yoksa baştan replay eder. as_of'ta her zaman tam replay yapılır."""
        snapshot = None
        if self._snapshots is not None and as_of is None:
            snapshot = self._snapshots.load_latest(account_id)
        if snapshot is None:
            stored = self._store.load(account_id, as_of)
            return Account.from_history(account_id, (s.event for s in stored))
        account = Account.from_snapshot(snapshot)
        for stored_event in self._store.load(account_id, after_version=snapshot.version):
            account.apply(stored_event.event)
        return account

    def _save(self, account: Account, events: list[DomainEvent]) -> Account:
        previous_version = account.version
        self._store.append(account.id, events, expected_version=previous_version)
        for event in events:
            account.apply(event)
        if self._should_snapshot(previous_version, account.version):
            self._snapshots.save(account.to_snapshot())
        return account

    def _should_snapshot(self, previous_version: int, new_version: int) -> bool:
        every = self._snapshot_every
        return self._snapshots is not None and new_version // every > previous_version // every
