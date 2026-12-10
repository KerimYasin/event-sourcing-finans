from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.api.routes import get_event_store, get_price_feed
from app.infrastructure.in_memory import InMemoryEventStore
from app.infrastructure.price_feed import StaticPriceFeed


@pytest.fixture
def client() -> TestClient:
    app = create_app()
    store = InMemoryEventStore()
    feed = StaticPriceFeed(
        {
            "BTC/TRY": Decimal("2500000.00"),
            "ETH/TRY": Decimal("75000.00"),
            "USDT/TRY": Decimal("50.00"),
        },
        source="binance",
    )
    app.dependency_overrides[get_event_store] = lambda: store
    app.dependency_overrides[get_price_feed] = lambda: feed
    return TestClient(app)


def test_full_exchange_flow_and_replay_by_version(client: TestClient) -> None:
    # 0. Piyasa fiyatlarını kontrol et
    prices = client.get("/market/prices").json()["prices"]
    assert prices["BTC/TRY"]["price"] == "2500000.00"
    assert prices["BTC/TRY"]["source"] == "binance"

    # 1. Hesap aç (v1: AccountOpened)
    opened = client.post("/accounts", json={"owner": "Kerim", "currency": "TRY"})
    assert opened.status_code == 201
    account_id = opened.json()["account_id"]

    # 2. TRY yatır (v2: FiatDeposited)
    dep = client.post(
        f"/accounts/{account_id}/fiat/deposit",
        json={"asset": "TRY", "amount": "100000.00", "reference": "FAST"},
    )
    assert dep.status_code == 200
    assert dep.json()["account"]["balances"]["TRY"]["available"] == "100000.00"
    assert dep.json()["events"][0]["event_type"] == "FiatDeposited"

    # 3. Market emriyle 0.01 BTC al (v3: MarketOrderExecuted, v4: FeeCharged)
    market = client.post(
        f"/accounts/{account_id}/orders/market",
        json={"pair": "BTC/TRY", "side": "BUY", "quantity": "0.01"},
    )
    assert market.status_code == 200
    market_body = market.json()
    assert [e["event_type"] for e in market_body["events"]] == [
        "MarketOrderExecuted",
        "FeeCharged",
    ]
    assert market_body["account"]["balances"]["TRY"]["available"] == "75000.00"
    assert market_body["account"]["balances"]["BTC"]["available"] == "0.00999000"

    # 4. Limit alış emri ver (v5: LimitOrderPlaced -> 20.000 TRY kilitlenir)
    limit = client.post(
        f"/accounts/{account_id}/orders/limit",
        json={
            "pair": "BTC/TRY",
            "side": "BUY",
            "quantity": "0.01",
            "limit_price": "2000000.00",
        },
    )
    assert limit.status_code == 201
    limit_body = limit.json()
    order_id = limit_body["order"]["order_id"]
    assert limit_body["account"]["balances"]["TRY"]["available"] == "55000.00"
    assert limit_body["account"]["balances"]["TRY"]["locked"] == "20000.00"
    assert limit_body["account"]["balances"]["TRY"]["total"] == "75000.00"

    # 5. Limit emrini iptal et (v6: OrderCancelled -> 20.000 TRY geri available olur)
    cancelled = client.post(f"/accounts/{account_id}/orders/{order_id}/cancel")
    assert cancelled.status_code == 200
    cancel_body = cancelled.json()
    assert cancel_body["order"]["status"] == "CANCELLED"
    assert cancel_body["account"]["balances"]["TRY"]["available"] == "75000.00"
    assert cancel_body["account"]["balances"]["TRY"]["locked"] == "0.00"

    # 6. Replay endpoint'ini farklı versiyonlarla çağır ve geçmiş bakiyeleri kanıtla
    r2 = client.get(f"/accounts/{account_id}/replay", params={"up_to_version": 2}).json()
    assert r2["final_version"] == 2
    assert r2["final_balances"]["TRY"]["available"] == "100000.00"
    assert r2["final_balances"]["BTC"]["available"] == "0"

    r3 = client.get(f"/accounts/{account_id}/replay", params={"up_to_version": 3}).json()
    assert r3["final_version"] == 3
    assert r3["final_balances"]["TRY"]["available"] == "75000.00"
    # Komisyon (v4) henüz uygulanmadığı için brüt 0.01 BTC
    assert r3["final_balances"]["BTC"]["available"] == "0.01"

    r5 = client.get(f"/accounts/{account_id}/replay", params={"up_to_version": 5}).json()
    assert r5["final_version"] == 5
    assert r5["final_balances"]["TRY"]["available"] == "55000.00"
    assert r5["final_balances"]["TRY"]["locked"] == "20000.00"
    assert r5["final_balances"]["BTC"]["available"] == "0.00999000"
    assert len(r5["open_orders"]) == 1

    r6 = client.get(f"/accounts/{account_id}/replay", params={"up_to_version": 6}).json()
    assert r6["final_version"] == 6
    assert r6["final_balances"]["TRY"]["available"] == "75000.00"
    assert r6["final_balances"]["TRY"]["locked"] == "0.00"
    assert r6["open_orders"] == []

    # 7. Balance endpoint'inde de up_to_version çalışmalı
    b5 = client.get(f"/accounts/{account_id}/balance", params={"up_to_version": 5}).json()
    assert b5["version"] == 5
    assert b5["balances"]["TRY"]["available"] == "55000.00"
    assert b5["balances"]["TRY"]["locked"] == "20000.00"


def test_limit_order_fill_and_auto_match(client: TestClient) -> None:
    account_id = client.post("/accounts", json={"owner": "Kerim", "currency": "TRY"}).json()[
        "account_id"
    ]
    client.post(
        f"/accounts/{account_id}/fiat/deposit",
        json={"asset": "TRY", "amount": "100000.00"},
    )

    # ETH/TRY anlık fiyat 75_000; 76_000 limit alış emri otomatik eşleşmeye uygun
    order_id = client.post(
        f"/accounts/{account_id}/orders/limit",
        json={
            "pair": "ETH/TRY",
            "side": "BUY",
            "quantity": "1.0",
            "limit_price": "76000.00",
        },
    ).json()["order"]["order_id"]

    # Kısmi manuel dolum: 0.4 ETH @ 75_000 TRY
    partial = client.post(
        f"/accounts/{account_id}/orders/{order_id}/fill",
        json={"fill_quantity": "0.4", "execution_price": "75000.00"},
    )
    assert partial.status_code == 200
    assert partial.json()["order"]["status"] == "PARTIALLY_FILLED"

    # Kalan 0.6 ETH otomatik piyasa eşleştirme ile dolsun
    matched = client.post(f"/accounts/{account_id}/orders/match")
    assert matched.status_code == 200
    assert [e["event_type"] for e in matched.json()["events"]] == ["OrderFilled", "FeeCharged"]
    # Toplam 1.0 ETH @ 75_000 TRY ödendi (76_000'den 1_000 TRY fiyat iyileşmesi iade)
    assert matched.json()["account"]["balances"]["TRY"]["available"] == "25000.00"
    assert matched.json()["account"]["balances"]["TRY"]["locked"] == "0.00"
    assert matched.json()["account"]["balances"]["ETH"]["available"] == "0.99900000"
