"""PostgreSQL entegrasyon testi: snapshots tablosu temizlendikten sonra yalnızca events tablosundan tam replay."""

from decimal import Decimal
from uuid import uuid4

import pytest

from app.application.handlers import AccountHandlers
from app.domain.models import CORE_ASSETS
from app.infrastructure.db import connect
from app.infrastructure.event_store import PostgresEventStore
from app.infrastructure.price_feed import StaticPriceFeed
from app.infrastructure.snapshot_store import PostgresSnapshotStore
from tests.test_replay_rebuild import run_complex_crypto_sequence

pytestmark = pytest.mark.integration


def test_postgres_replay_matches_after_clearing_snapshots(
    pg_store: PostgresEventStore, database_url: str
) -> None:
    snapshots = PostgresSnapshotStore(database_url)
    feed = StaticPriceFeed(
        {
            "BTC/TRY": Decimal("2500000.00"),
            "ETH/TRY": Decimal("79000.00"),
            "USDT/TRY": Decimal("51.00"),
        },
        source="binance",
    )
    handlers = AccountHandlers(pg_store, snapshots, snapshot_every=5, price_feed=feed)
    account_id = uuid4()

    live = run_complex_crypto_sequence(handlers, account_id)
    captured_balances = dict(live.balances)
    captured_orders = dict(live.orders)
    captured_version = live.version

    # Snapshot tablosunu temizle (events tablosuna kesinlikle dokunulmaz)
    with connect(database_url) as conn:
        conn.execute("DELETE FROM snapshots WHERE aggregate_id = %s", (account_id,))
    assert snapshots.load_latest(account_id) is None

    # Yalnızca PostgreSQL events tablosundan sıfırdan yeniden hesapla
    rebuilt = AccountHandlers(pg_store, snapshots, price_feed=feed).get_account(account_id)

    assert rebuilt.version == captured_version
    assert rebuilt.orders == captured_orders
    for asset in CORE_ASSETS:
        assert rebuilt.balances[asset.value] == captured_balances[asset.value]
