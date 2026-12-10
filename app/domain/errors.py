"""Domain'e özgü hata sınıfları. API katmanı bunları HTTP kodlarına çevirir."""


class DomainError(Exception):
    """Tüm domain hatalarının tabanı."""


class AccountNotFound(DomainError):
    """Hesap yok veya henüz açılmamış."""


class AccountAlreadyExists(DomainError):
    """Aynı hesap ikinci kez açılmak istendi."""


class InvalidAmount(DomainError):
    """Tutar veya miktar pozitif ve sonlu bir Decimal değil."""


class InsufficientFunds(DomainError):
    """İşlem için gerekli kullanılabilir bakiye yetersiz."""


class ConcurrencyError(DomainError):
    """Beklenen versiyon event store'daki versiyonla uyuşmuyor."""


class UnsupportedAsset(DomainError):
    """Desteklenmeyen varlık kodu (TRY, USDT, BTC, ETH dışında)."""


class UnsupportedPair(DomainError):
    """Desteklenmeyen işlem paritesi."""


class InvalidOrderSide(DomainError):
    """Geçersiz emir yönü (BUY veya SELL beklenir)."""


class OrderNotFound(DomainError):
    """Belirtilen emir kimliği bu hesapta bulunamadı."""


class OrderNotActive(DomainError):
    """Emir zaten tamamen dolmuş veya iptal edilmiş."""


class InvalidOrderPrice(DomainError):
    """Emir veya eşleşme fiyatı geçersiz ya da limit koşulunu ihlal ediyor."""


class InvalidFillQuantity(DomainError):
    """Eşleşme miktarı pozitif değil veya kalan emir miktarını aşıyor."""


class PriceUnavailable(DomainError):
    """İstenen parite için fiyat bilgisi alınamadı."""
