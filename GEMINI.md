---
description: Event Sourcing tabanlı finansal ve kripto işlem takip sistemi kalıcı çalışma kuralları
---

# Kalıcı Çalışma Kuralları

Bu projede yapılan tüm geliştirme, mimari tasarım, veritabanı şeması, iş mantığı ve test çalışmalarında aşağıdaki kurallara kesinlikle uyulur:

## 1. Event Sourcing ve Bakiye Hesaplama
- **Bakiyeler (TRY, USDT, BTC, ETH — kullanılabilir ve kilitli)** hiçbir zaman doğrudan veritabanında güncellenmez (`UPDATE`/`DELETE` ile bakiye değiştirilmez).
- Tüm varlık bakiyeleri (kullanılabilir ve emirde kilitli tutarlar dahil) yalnızca **Event Store**'daki olay dizisinin baştan işlenmesiyle (**replay / projection**) hesaplanır.
- Event Store **append-only** yapıdadır; kaydedilmiş olaylar değiştirilemez ve silinemez.
- Eşzamanlılık kontrolü (`expected_version` / optimistic concurrency) korunur; versiyon çakışmasında hata (`ConcurrencyError` / HTTP 409) döndürülür.

## 2. Hassas Ondalık (Decimal) Zorunluluğu
- Kripto miktar, fiyat, tutar ve komisyon hesaplamalarında **kesinlikle `float` veya `double` kullanılmaz**.
- Tüm finansal ve kripto hesaplamalarında hassas ondalık tipi (`Decimal` / `BigDecimal` veya en küçük birim) kullanılır.
- API (JSON) ve veritabanı (JSONB / `NUMERIC`) katmanlarında hassasiyet kaybını önlemek için değerler string veya `NUMERIC` olarak taşınır; hiçbir noktada `float`'a dönüştürülmez.

## 3. Değiştirilemez Alım-Satım ve Emir Olayları
- Her alım-satım ve limit emri değişikliği — **oluşturma, eşleşme (kısmi veya tam), iptal ve komisyon kesintisi** dahil — ayrı birer **değiştirilemez (immutable) Event** olarak kaydedilir (ör. `frozen=True` dataclass).
- Event isimleri geçmiş zamanlı (past-tense) olur ve iş gerçekleştiği andaki tüm gerekli alanları (varlık/parite, miktar, fiyat, komisyon, emir kimliği vb.) taşır.
- Domain/Aggregate komut metotları durumu doğrudan mutasyona uğratmaz; yalnızca iş kurallarını doğrulayıp yeni event listesi üretir. Durum yalnızca `apply(event)` ile güncellenir.

## 4. Mimari ve Kod Kalitesi
- Katman bağımlılığı yönü: `api -> application -> domain` ve `infrastructure -> domain`. `domain` katmanı saf Python kalır (framework veya DB bağımlılığı içermez).
- Domain kuralları özel hata sınıflarıyla (`app/domain/errors.py`) ifade edilir ve API katmanında uygun HTTP durum kodlarına çevrilir.
- Her yeni iş kuralı, olay tipi ve uç nokta için ilgili birim/API testleri eklenir veya güncellenir.
