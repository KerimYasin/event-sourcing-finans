from decimal import Decimal
from uuid import uuid4

import pytest

from app.application.commands import Deposit, OpenAccount
from app.application.handlers import AccountHandlers
from app.infrastructure.event_store import PostgresEventStore

pytestmark = pytest.mark.integration


def test_balance_as_of_uses_occurred_at(pg_store: PostgresEventStore) -> None:
    handlers = AccountHandlers(pg_store)
    account_id = uuid4()
    handlers.open_account(OpenAccount(account_id, "Kerim", "TRY"))
    handlers.deposit(Deposit(account_id, Decimal("100")))
    handlers.deposit(Deposit(account_id, Decimal("50")))

    first_deposit_at = pg_store.load(account_id)[1].occurred_at

    assert handlers.get_account(account_id, as_of=first_deposit_at).balance == Decimal("100")
    assert handlers.get_account(account_id).balance == Decimal("150")
