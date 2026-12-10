from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest

from app.domain.errors import PriceUnavailable
from app.infrastructure.price_feed import ResilientPriceFeed


class MutableClock:
    def __init__(self, start: datetime) -> None:
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: int) -> None:
        self.current += timedelta(seconds=seconds)


def test_binance_primary_and_ttl_cache() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert "api.binance.com" in str(request.url)
        return httpx.Response(
            200,
            text='[{"symbol":"BTCTRY","price":"2443887.00000000"},{"symbol":"ETHTRY","price":"74760.00000000"}]',
        )

    clock = MutableClock(datetime(2026, 12, 10, 12, 0, tzinfo=UTC))
    feed = ResilientPriceFeed(
        ttl_seconds=15,
        clock=clock,
        transport=httpx.MockTransport(handler),
    )

    first = feed.get_prices(["BTC/TRY", "ETH/TRY"])
    assert calls == 1
    assert first["BTC/TRY"].price == Decimal("2443887.00000000")
    assert isinstance(first["BTC/TRY"].price, Decimal)
    assert first["BTC/TRY"].source == "binance"
    assert first["BTC/TRY"].is_stale is False

    clock.advance(5)
    second = feed.get_prices(["BTC/TRY", "ETH/TRY"])
    assert calls == 1  # Cache'den dönmeli
    assert second["BTC/TRY"].source == "cache"
    assert second["BTC/TRY"].is_stale is False


def test_btcturk_fallback_parses_numbers_as_decimal_without_float() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "api.binance.com" in str(request.url):
            raise httpx.ConnectError("Binance unreachable")
        return httpx.Response(
            200,
            text=(
                '{"success":true,"code":0,"message":"",'
                '"data":[{"pair":"BTCTRY","last":2450123.45},{"pair":"USDTTRY","last":51.05}]}'
            ),
        )

    feed = ResilientPriceFeed(ttl_seconds=15, transport=httpx.MockTransport(handler))
    quotes = feed.get_prices(["BTC/TRY", "USDT/TRY"])

    assert quotes["BTC/TRY"].source == "btcturk"
    assert quotes["BTC/TRY"].price == Decimal("2450123.45")
    assert isinstance(quotes["BTC/TRY"].price, Decimal)
    assert quotes["USDT/TRY"].price == Decimal("51.05")


def test_stale_cache_and_static_fallback_when_all_apis_fail() -> None:
    fail_all = False

    def handler(request: httpx.Request) -> httpx.Response:
        if fail_all:
            raise httpx.ConnectError("Offline")
        return httpx.Response(200, text='[{"symbol":"BTCTRY","price":"2500000.00"}]')

    clock = MutableClock(datetime(2026, 12, 10, 12, 0, tzinfo=UTC))
    feed = ResilientPriceFeed(
        ttl_seconds=10,
        fallback_prices={"ETH/TRY": Decimal("75000.00")},
        clock=clock,
        transport=httpx.MockTransport(handler),
    )

    # Önce BTC/TRY canlı alınıp cache'lensin
    live = feed.get_price("BTC/TRY")
    assert live.source == "binance"

    # Ağ kopsun ve TTL dolsun
    fail_all = True
    clock.advance(30)

    stale = feed.get_price("BTC/TRY")
    assert stale.source == "stale_cache"
    assert stale.is_stale is True
    assert stale.price == Decimal("2500000.00")

    fallback = feed.get_price("ETH/TRY")
    assert fallback.source == "fallback"
    assert fallback.is_stale is True
    assert fallback.price == Decimal("75000.00")

    with pytest.raises(PriceUnavailable):
        feed.get_price("USDT/TRY")
