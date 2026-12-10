"""Binance (birincil) -> BtcTurk (ikincil) -> Cache -> Statik Fallback fiyat servisi.

Tüm fiyat hesaplamaları ve JSON ayrıştırma işlemleri kesinlikle Decimal ile yapılır;
hiçbir noktada float nesnesi oluşturulmaz.
"""

import json
import os
import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx

from app.application.ports import PriceQuote
from app.domain.errors import PriceUnavailable
from app.domain.models import SUPPORTED_PAIRS, normalize_pair

BINANCE_TICKER_URL = "https://api.binance.com/api/v3/ticker/price"
BTCTURK_TICKER_URL = "https://api.btcturk.com/api/v2/ticker"

DEFAULT_PAIRS: tuple[str, ...] = ("BTC/TRY", "ETH/TRY", "USDT/TRY")

PAIR_TO_EXCHANGE_SYMBOL: dict[str, str] = {
    pair: pair.replace("/", "") for pair in SUPPORTED_PAIRS
}
EXCHANGE_SYMBOL_TO_PAIR: dict[str, str] = {
    symbol: pair for pair, symbol in PAIR_TO_EXCHANGE_SYMBOL.items()
}

DEFAULT_FALLBACK_PRICES: dict[str, Decimal] = {
    "BTC/TRY": Decimal("2443887.00"),
    "ETH/TRY": Decimal("74760.00"),
    "USDT/TRY": Decimal("51.03"),
    "BTC/USDT": Decimal("47891.18"),
    "ETH/USDT": Decimal("1465.02"),
}


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _to_positive_decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() and value > 0 else None
    if isinstance(value, (str, int)):
        try:
            parsed = Decimal(str(value))
        except Exception:
            return None
        return parsed if parsed.is_finite() and parsed > 0 else None
    return None


class StaticPriceFeed:
    """Testler ve çevrimdışı kullanım için sabit Decimal fiyat sağlayıcı."""

    def __init__(
        self,
        prices: dict[str, Decimal],
        source: str = "static",
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._prices = {normalize_pair(k): v for k, v in prices.items()}
        self._source = source
        self._clock = clock

    def get_price(self, pair: str) -> PriceQuote:
        norm = normalize_pair(pair)
        if norm not in self._prices:
            raise PriceUnavailable(f"Fiyat bulunamadı: {norm}")
        return PriceQuote(
            pair=norm,
            price=self._prices[norm],
            source=self._source,
            fetched_at=self._clock(),
            is_stale=False,
        )

    def get_prices(self, pairs: Sequence[str] | None = None) -> dict[str, PriceQuote]:
        targets = [normalize_pair(p) for p in (pairs or list(self._prices.keys()))]
        return {pair: self.get_price(pair) for pair in targets}


class ResilientPriceFeed:
    """TTL cache, çoklu public API (Binance -> BtcTurk) ve fallback destekli fiyat servisi."""

    def __init__(
        self,
        ttl_seconds: int = 15,
        timeout_seconds: int = 3,
        fallback_prices: dict[str, Decimal] | None = None,
        clock: Callable[[], datetime] = _utc_now,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._ttl = timedelta(seconds=ttl_seconds)
        self._timeout = timeout_seconds
        self._fallback_prices: dict[str, Decimal] = dict(
            DEFAULT_FALLBACK_PRICES if fallback_prices is None else fallback_prices
        )
        self._clock = clock
        self._transport = transport
        self._cache: dict[str, PriceQuote] = {}
        self._lock = threading.Lock()

    def get_price(self, pair: str) -> PriceQuote:
        norm = normalize_pair(pair)
        quotes = self.get_prices([norm])
        if norm not in quotes:
            raise PriceUnavailable(f"Parite fiyatı alınamadı: {norm}")
        return quotes[norm]

    def get_prices(self, pairs: Sequence[str] | None = None) -> dict[str, PriceQuote]:
        targets = [normalize_pair(p) for p in (pairs or DEFAULT_PAIRS)]
        now = self._clock()

        results: dict[str, PriceQuote] = {}
        missing: list[str] = []

        with self._lock:
            for pair in targets:
                cached = self._cache.get(pair)
                if cached is not None and (now - cached.fetched_at) <= self._ttl:
                    results[pair] = PriceQuote(
                        pair=cached.pair,
                        price=cached.price,
                        source="cache",
                        fetched_at=cached.fetched_at,
                        is_stale=False,
                    )
                else:
                    missing.append(pair)

        if not missing:
            return results

        # 1. Birincil sağlayıcı: Binance Public API (JSON string fiyat)
        binance_prices = self._fetch_binance(missing)
        if binance_prices:
            self._store_fresh(binance_prices, source="binance", fetched_at=now, results=results)
            missing = [p for p in missing if p not in results]

        # 2. İkincil sağlayıcı: BtcTurk Public API (parse_float=Decimal ile sıfır float)
        if missing:
            btcturk_prices = self._fetch_btcturk(missing)
            if btcturk_prices:
                self._store_fresh(btcturk_prices, source="btcturk", fetched_at=now, results=results)
                missing = [p for p in missing if p not in results]

        # 3. Bayat cache ve son çare statik fallback
        if missing:
            with self._lock:
                for pair in missing:
                    stale = self._cache.get(pair)
                    if stale is not None:
                        results[pair] = PriceQuote(
                            pair=stale.pair,
                            price=stale.price,
                            source="stale_cache",
                            fetched_at=stale.fetched_at,
                            is_stale=True,
                        )
                    elif pair in self._fallback_prices:
                        results[pair] = PriceQuote(
                            pair=pair,
                            price=self._fallback_prices[pair],
                            source="fallback",
                            fetched_at=now,
                            is_stale=True,
                        )
                    else:
                        raise PriceUnavailable(f"Parite fiyatı alınamadı: {pair}")

        return results

    def _store_fresh(
        self,
        fetched: dict[str, Decimal],
        source: str,
        fetched_at: datetime,
        results: dict[str, PriceQuote],
    ) -> None:
        with self._lock:
            for pair, price in fetched.items():
                quote = PriceQuote(
                    pair=pair,
                    price=price,
                    source=source,
                    fetched_at=fetched_at,
                    is_stale=False,
                )
                self._cache[pair] = quote
                results[pair] = quote

    def _make_client(self) -> httpx.Client:
        return httpx.Client(timeout=self._timeout, transport=self._transport)

    def _fetch_binance(self, pairs: Sequence[str]) -> dict[str, Decimal]:
        symbols = [PAIR_TO_EXCHANGE_SYMBOL[p] for p in pairs if p in PAIR_TO_EXCHANGE_SYMBOL]
        if not symbols:
            return {}
        try:
            with self._make_client() as client:
                response = client.get(
                    BINANCE_TICKER_URL,
                    params={"symbols": json.dumps(symbols, separators=(",", ":"))},
                )
                response.raise_for_status()
            payload = json.loads(response.text, parse_float=Decimal, parse_int=Decimal)
        except Exception:
            return {}

        if not isinstance(payload, list):
            return {}

        parsed: dict[str, Decimal] = {}
        for item in payload:
            if not isinstance(item, dict):
                continue
            symbol = item.get("symbol")
            price = _to_positive_decimal(item.get("price"))
            if isinstance(symbol, str) and symbol in EXCHANGE_SYMBOL_TO_PAIR and price is not None:
                parsed[EXCHANGE_SYMBOL_TO_PAIR[symbol]] = price
        return parsed

    def _fetch_btcturk(self, pairs: Sequence[str]) -> dict[str, Decimal]:
        wanted = set(pairs)
        try:
            with self._make_client() as client:
                response = client.get(BTCTURK_TICKER_URL)
                response.raise_for_status()
            # JSON number alanları doğrudan Decimal olarak ayrıştırılır; float oluşmaz.
            payload = json.loads(response.text, parse_float=Decimal, parse_int=Decimal)
        except Exception:
            return {}

        if not isinstance(payload, dict) or not payload.get("success"):
            return {}
        items = payload.get("data")
        if not isinstance(items, list):
            return {}

        parsed: dict[str, Decimal] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            symbol = item.get("pair")
            if not isinstance(symbol, str) or symbol not in EXCHANGE_SYMBOL_TO_PAIR:
                continue
            pair = EXCHANGE_SYMBOL_TO_PAIR[symbol]
            if pair not in wanted:
                continue
            price = _to_positive_decimal(item.get("last"))
            if price is not None:
                parsed[pair] = price
        return parsed


def create_default_price_feed() -> ResilientPriceFeed:
    """Ortam değişkenlerinden yapılandırılmış varsayılan fiyat servisini oluşturur."""
    ttl = int(os.environ.get("PRICE_CACHE_TTL_SECONDS", "15"))
    fallback = dict(DEFAULT_FALLBACK_PRICES)
    raw_fallback = os.environ.get("FALLBACK_PRICES_JSON")
    if raw_fallback:
        parsed = json.loads(raw_fallback, parse_float=Decimal, parse_int=Decimal)
        if isinstance(parsed, dict):
            for pair, val in parsed.items():
                dec = _to_positive_decimal(val)
                if dec is not None:
                    fallback[normalize_pair(pair)] = dec
    return ResilientPriceFeed(ttl_seconds=ttl, fallback_prices=fallback)
