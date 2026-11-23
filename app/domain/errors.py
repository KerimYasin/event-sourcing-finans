"""Domain'e özgü hata sınıfları. API katmanı bunları HTTP kodlarına çevirir."""


class DomainError(Exception):
    """Tüm domain hatalarının tabanı."""


class AccountNotFound(DomainError):
    """Hesap yok veya henüz açılmamış."""


class AccountAlreadyExists(DomainError):
    """Aynı hesap ikinci kez açılmak istendi."""


class InvalidAmount(DomainError):
    """Tutar pozitif ve sonlu bir Decimal değil."""


class InsufficientFunds(DomainError):
    """Çekilmek istenen tutar bakiyeden büyük."""


class ConcurrencyError(DomainError):
    """Beklenen versiyon event store'daki versiyonla uyuşmuyor."""
