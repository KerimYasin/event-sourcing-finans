from decimal import Decimal
from uuid import UUID

from app.application.commands import Deposit, OpenAccount, Withdraw
from app.application.handlers import AccountHandlers

TOTAL_EVENTS = 120


def run_operations(handlers: AccountHandlers, account_id: UUID) -> None:
    """Hesabı açar ve toplam TOTAL_EVENTS event olacak şekilde yatırma/çekme yapar."""
    handlers.open_account(OpenAccount(account_id, "Kerim", "TRY"))
    for i in range(1, TOTAL_EVENTS):
        if i % 3 == 0:
            handlers.withdraw(Withdraw(account_id, Decimal("1.25")))
        else:
            handlers.deposit(Deposit(account_id, Decimal(f"{i}.10")))
