"""Çoklu varlık cüzdan ve borsa emir modelleri (saf Python, Decimal tabanlı)."""

from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from enum import StrEnum
from uuid import UUID

from app.domain.errors import InvalidOrderSide, UnsupportedAsset, UnsupportedPair


class Asset(StrEnum):
    """Sistemde desteklenen finansal ve kripto varlıklar."""

    TRY = "TRY"
    USDT = "USDT"
    BTC = "BTC"
    ETH = "ETH"


ASSET_QUANTUM: dict[Asset, Decimal] = {
    Asset.TRY: Decimal("0.01"),
    Asset.USDT: Decimal("0.0001"),
    Asset.BTC: Decimal("0.00000001"),
    Asset.ETH: Decimal("0.00000001"),
}

CORE_ASSETS: tuple[Asset, ...] = (Asset.TRY, Asset.USDT, Asset.BTC, Asset.ETH)

SUPPORTED_PAIRS: dict[str, tuple[Asset, Asset]] = {
    "BTC/TRY": (Asset.BTC, Asset.TRY),
    "ETH/TRY": (Asset.ETH, Asset.TRY),
    "USDT/TRY": (Asset.USDT, Asset.TRY),
    "BTC/USDT": (Asset.BTC, Asset.USDT),
    "ETH/USDT": (Asset.ETH, Asset.USDT),
}


class OrderSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class OrderStatus(StrEnum):
    OPEN = "OPEN"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class AssetBalance:
    """Tek bir varlığın kullanılabilir ve kilitli bakiyesi (immutable)."""

    available: Decimal = Decimal("0")
    locked: Decimal = Decimal("0")

    @property
    def total(self) -> Decimal:
        return self.available + self.locked


@dataclass(frozen=True)
class LimitOrder:
    """Replay ile yeniden kurulan limit emri durumu (immutable)."""

    order_id: UUID
    pair: str
    side: OrderSide
    price: Decimal
    quantity: Decimal
    filled_quantity: Decimal
    locked_asset: Asset
    locked_remaining: Decimal
    status: OrderStatus

    @property
    def remaining_quantity(self) -> Decimal:
        return self.quantity - self.filled_quantity


def parse_asset(value: str | Asset) -> Asset:
    """Varlık kodunu doğrular ve Asset enum'una çevirir."""
    if isinstance(value, Asset):
        return value
    normalized = value.strip().upper()
    try:
        return Asset(normalized)
    except ValueError as exc:
        raise UnsupportedAsset(f"Desteklenmeyen varlık: {value!r}") from exc


def parse_pair(pair: str) -> tuple[Asset, Asset]:
    """İşlem paritesini doğrular ve (base, quote) çiftini döndürür."""
    normalized = pair.strip().upper()
    if normalized not in SUPPORTED_PAIRS:
        raise UnsupportedPair(f"Desteklenmeyen parite: {pair!r}")
    return SUPPORTED_PAIRS[normalized]


def normalize_pair(pair: str) -> str:
    """Pariteyi doğrular ve standart 'BASE/QUOTE' biçiminde döndürür."""
    parse_pair(pair)
    return pair.strip().upper()


def parse_side(side: str | OrderSide) -> OrderSide:
    """Emir yönünü doğrular ve OrderSide enum'una çevirir."""
    if isinstance(side, OrderSide):
        return side
    normalized = side.strip().upper()
    try:
        return OrderSide(normalized)
    except ValueError as exc:
        raise InvalidOrderSide(f"Geçersiz emir yönü: {side!r}") from exc


def quantize_asset(amount: Decimal, asset: Asset, rounding: str = ROUND_DOWN) -> Decimal:
    """Verilen tutarı varlığın tanımlı ondalık hassasiyetine yuvarlar."""
    return amount.quantize(ASSET_QUANTUM[asset], rounding=rounding)


def quantize_money(amount: Decimal, asset: Asset) -> Decimal:
    """Hesaplanan toplam tutar ve komisyonlar için standart ROUND_HALF_UP yuvarlama."""
    return amount.quantize(ASSET_QUANTUM[asset], rounding=ROUND_HALF_UP)
