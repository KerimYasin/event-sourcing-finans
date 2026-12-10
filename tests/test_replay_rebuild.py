"""Ana gereksinim entegrasyon testi: durumu yalnızca Event Store replay ile kuruşu kuruşuna yeniden hesaplama."""

from decimal import Decimal
from uuid import UUID, uuid4

from app.application.commands import (
    CancelOrder,
    DepositFiat,
    ExecuteMarketOrder,
    FillOrder,
    OpenAccount,
    PlaceLimitOrder,
)
from app.application.handlers import AccountHandlers
from app.domain.account import Account
from app.domain.models import CORE_ASSETS, Asset, AssetBalance, OrderStatus
from app.infrastructure.in_memory import InMemoryEventStore, InMemorySnapshotStore
from app.infrastructure.mapper import from_record, to_record
from app.infrastructure.price_feed import StaticPriceFeed


def run_complex_crypto_sequence(
    handlers: AccountHandlers,
    account_id: UUID,
) -> Account:
    """Yatırma, market alım, limit emri, kısmi/tam eşleşme, iptal ve satış dizisini çalıştırır."""
    handlers.open_account(OpenAccount(account_id, "Kerim Yasin", "TRY"))

    # 1. TRY ve USDT yatırma
    handlers.deposit_fiat(DepositFiat(account_id, "TRY", Decimal("250000.00"), "FAST Havale"))
    handlers.deposit_fiat(DepositFiat(account_id, "USDT", Decimal("500.0000"), "Cüzdan Transferi"))

    # 2. Piyasa emri ile BTC alımı (0.02 BTC @ 2_500_000 TRY = 50_000 TRY, komisyon 0.00002000 BTC)
    handlers.execute_market_order(
        ExecuteMarketOrder(account_id, uuid4(), "BTC/TRY", "BUY", Decimal("0.02000000"))
    )

    # 3. ETH/TRY limit alış emri aç (1.0 ETH @ 80_000 TRY -> 80_000 TRY kilitlenir)
    eth_buy_order_id = uuid4()
    handlers.place_limit_order(
        PlaceLimitOrder(
            account_id,
            eth_buy_order_id,
            "ETH/TRY",
            "BUY",
            Decimal("1.00000000"),
            Decimal("80000.00"),
        )
    )

    # 4. Kısmi eşleşme (0.4 ETH @ 78_000 TRY -> fiyat iyileşmesi iadesi + komisyon)
    handlers.fill_order(
        FillOrder(
            account_id,
            eth_buy_order_id,
            fill_quantity=Decimal("0.40000000"),
            execution_price=Decimal("78000.00"),
        )
    )

    # 5. Kalan 0.6 ETH'nin tam eşleşmesi (0.6 ETH @ 79_000 TRY -> fiyat iyileşmesi iadesi + komisyon)
    handlers.fill_order(
        FillOrder(
            account_id,
            eth_buy_order_id,
            fill_quantity=Decimal("0.60000000"),
            execution_price=Decimal("79000.00"),
        )
    )

    # 6. İkinci limit alış emri aç ve iptal et (0.01 BTC @ 2_100_000 TRY -> 21_000 TRY kilitlenir ve çözülür)
    cancelled_order_id = uuid4()
    handlers.place_limit_order(
        PlaceLimitOrder(
            account_id,
            cancelled_order_id,
            "BTC/TRY",
            "BUY",
            Decimal("0.01000000"),
            Decimal("2100000.00"),
        )
    )
    handlers.cancel_order(CancelOrder(account_id, cancelled_order_id, "USER_REQUESTED"))

    # 7. Açık kalacak bir limit satış emri ver (0.25 ETH @ 90_000 TRY -> 0.25 ETH kilitli kalır)
    open_sell_order_id = uuid4()
    handlers.place_limit_order(
        PlaceLimitOrder(
            account_id,
            open_sell_order_id,
            "ETH/TRY",
            "SELL",
            Decimal("0.25000000"),
            Decimal("90000.00"),
        )
    )

    # 8. Piyasa emri ile BTC satışı (0.005 BTC @ 2_500_000 TRY = 12_500 TRY, komisyon 12.50 TRY)
    result = handlers.execute_market_order(
        ExecuteMarketOrder(account_id, uuid4(), "BTC/TRY", "SELL", Decimal("0.00500000"))
    )
    return result.account


def test_complex_crypto_state_rebuilt_penny_for_penny_from_event_store() -> None:
    """Güncel hesap durumu ve snapshot'lar silindikten sonra yalnızca event dizisinden birebir yeniden kurulur."""
    store = InMemoryEventStore()
    snapshots = InMemorySnapshotStore()
    feed = StaticPriceFeed(
        {
            "BTC/TRY": Decimal("2500000.00"),
            "ETH/TRY": Decimal("79000.00"),
            "USDT/TRY": Decimal("51.00"),
        },
        source="binance",
    )
    # Her 5 event'te bir snapshot alacak şekilde çalıştır
    handlers = AccountHandlers(store, snapshots, snapshot_every=5, price_feed=feed)
    account_id = uuid4()

    live_account = run_complex_crypto_sequence(handlers, account_id)

    # Önce elle hesaplanmış kesin beklenen değerleri (kuruş/satoshi hassasiyetiyle) doğrula:
    # TRY: 250_000 - 50_000 (BTC buy) - 31_200 (0.4 ETH @ 78k) - 47_400 (0.6 ETH @ 79k)
    #      - 21_000 + 21_000 (cancelled) + 12_500 (BTC sell) - 12.50 (BTC sell fee) = 133_887.50
    expected_balances = {
        Asset.TRY.value: AssetBalance(available=Decimal("133887.50"), locked=Decimal("0.00")),
        Asset.USDT.value: AssetBalance(available=Decimal("500.0000"), locked=Decimal("0")),
        Asset.BTC.value: AssetBalance(available=Decimal("0.01498000"), locked=Decimal("0")),
        Asset.ETH.value: AssetBalance(available=Decimal("0.74900000"), locked=Decimal("0.25000000")),
    }
    for asset in CORE_ASSETS:
        assert live_account.balances[asset.value] == expected_balances[asset.value]

    # Canlı durumun kopyasını sakla
    captured_balances = dict(live_account.balances)
    captured_orders = dict(live_account.orders)
    captured_version = live_account.version
    assert snapshots.load_latest(account_id) is not None

    # --- BELLEKTEKİ DURUMU VE SNAPSHOT TABLOSUNU TAMAMEN TEMİZLE ---
    del live_account
    snapshots._snapshots.clear()
    assert snapshots.load_latest(account_id) is None

    # Yalnızca Event Store'daki olayları JSONB kayıt formatından (to_record -> from_record)
    # geçirerek sıfırdan temiz bir Account üzerinde oynat
    raw_stored_events = store.load(account_id)
    assert len(raw_stored_events) == captured_version
    persisted_records = [to_record(s.event) for s in raw_stored_events]
    rehydrated_events = [from_record(ev_type, payload) for ev_type, payload in persisted_records]

    rebuilt_direct = Account.from_history(account_id, rehydrated_events)

    # Ayrıca snapshot'sız taze bir AccountHandlers örneği ile replay sorgula
    fresh_handlers = AccountHandlers(store, snapshots=None, price_feed=feed)
    rebuilt_via_handler = fresh_handlers.get_account(account_id)
    timeline = fresh_handlers.replay_timeline(account_id)

    # --- KURUŞU KURUŞUNA VE SATOSHİ'Sİ SATOSHİ'SİNE EŞİTLİK DOĞRULAMASI ---
    for rebuilt in (rebuilt_direct, rebuilt_via_handler):
        assert rebuilt.version == captured_version
        assert rebuilt.orders == captured_orders
        for asset in CORE_ASSETS:
            key = asset.value
            assert rebuilt.balances[key].available == captured_balances[key].available
            assert rebuilt.balances[key].locked == captured_balances[key].locked
            assert rebuilt.balances[key].total == captured_balances[key].total

    # Zaman çizelgesindeki son adım da birebir aynı olmalı ve açık/kapalı emir durumları tutmalı
    assert len(timeline) == captured_version
    for asset in CORE_ASSETS:
        assert timeline[-1].balances[asset.value] == captured_balances[asset.value]

    statuses = {o.status for o in rebuilt_via_handler.orders.values()}
    assert statuses == {OrderStatus.FILLED, OrderStatus.CANCELLED, OrderStatus.OPEN}
