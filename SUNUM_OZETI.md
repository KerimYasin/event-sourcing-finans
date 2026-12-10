# Sunum Özeti — Event Sourcing Tabanlı Kripto & Finansal İşlem Takip Sistemi

> **Temel Prensip:** Sistemde hiçbir varlık bakiyesi (`TRY`, `USDT`, `BTC`, `ETH` — kullanılabilir veya kilitli) veritabanında `UPDATE`/`DELETE` ile güncellenmez. Tüm cüzdan bakiyeleri ve açık emirler yalnızca **append-only Event Store**'daki değiştirilemez olay dizisinin baştan oynatılmasıyla (**Replay**) hesaplanır.

---

## 1. Binance / BtcTurk Mekanikleri → Proje Event Karşılıkları

| Borsa Mekaniği (Binance / BtcTurk) | Projedeki Immutable Event | Bakiye Etkisi (`Available` / `Locked`) |
|---|---|---|
| **Hesap / Cüzdan Açma** | `AccountOpened` | 4 varlık (`TRY`, `USDT`, `BTC`, `ETH`) sıfır `available`/`locked` ile başlatılır |
| **FAST / Havale ile TRY veya Varlık Yatırma** | `FiatDeposited` *(+ geriye dönük uyumlu `MoneyDeposited` / `MoneyWithdrawn`)* | İlgili varlığın `available` bakiyesi artar |
| **Piyasa Emri (Market Al / Sat)** | `MarketOrderExecuted` | **Alım (`BUY`):** `TRY.available` azalır, coin `available` artar<br>**Satım (`SELL`):** Coin `available` azalır, `TRY.available` artar |
| **Alım-Satım Komisyonu (%0.1 Taker/Maker)** | `FeeCharged` *(ayrı olay)* | İşlemle atomik kaydedilir; alınan varlığın `available` bakiyesinden kesilir |
| **Limit Emri Açma (Emir Defterine Yazma)** | `LimitOrderPlaced` | **Alım (`BUY`):** `miktar × limit_fiyat` kadar `TRY` `available → locked` taşınır<br>**Satım (`SELL`):** `miktar` kadar coin `available → locked` taşınır |
| **Limit Emri Eşleşmesi (Kısmi veya Tam)** | `OrderFilled` + `FeeCharged` | Kilitli tutar `locked`'dan düşülür, karşı varlık `available`'a eklenir; daha iyi fiyattan eşleşme olursa fiyat farkı `available`'a iade edilir |
| **Limit Emri İptali** | `OrderCancelled` | Kalan kilitli tutar `locked → available` olarak serbest bırakılır |

---

## 2. Mimari ve Mühendislik Garantileri

- **Durumu Olay Dizisinden Yeniden Hesaplama (Replay Proof):** `tests/test_replay_rebuild.py` entegrasyon testi; yatırma, piyasa alımı, limit emri, kısmi + tam eşleşme, iptal ve piyasa satışı sonrasında bellek/snapshot durumunu tamamen siler ve yalnızca Event Store'u sıfırdan oynatarak tüm coin bakiyelerinin **kuruşu kuruşuna / satoshi'si satoshi'sine** aynı çıktığını kanıtlar.
- **Sıfır `float` / Kesin Ondalık (`Decimal` & `BigInt`):** Backend'de tüm fiyat, miktar ve komisyon hesaplamaları Python `Decimal` (DB/JSON'da string), arayüzde ise 8 ondalıklı `BigInt` ile yapılır.
- **Dayanıklı Canlı Fiyat Servisi:** API anahtarı gerektirmeden `BTC/TRY`, `ETH/TRY`, `USDT/TRY` kurlarını **Binance (birincil) → BtcTurk (ikincil, `parse_float=Decimal`) → 15 sn TTL Cache → Stale Cache → Statik Fallback** zinciriyle çeker; internet kesilse dahi sistem çalışmaya devam eder.
- **Zaman Makinesi (Time-Travel):** `GET /accounts/{id}/replay?up_to_version=N` ve `?as_of=<ISO-8601>` ile geçmiş herhangi bir event indeksindeki veya tarihteki tüm coin bakiyeleri (`available`/`locked`) ve açık emirler anında yeniden üretilir.
- **Eşzamanlılık Koruması:** PostgreSQL `UNIQUE (aggregate_id, version)` ve `expected_version` kontrolü ile çakışan yazmalarda `409 Conflict` (`ConcurrencyError`) döner.

---

## 3. Canlı Sunum Akışı (3 Dakikalık Demo)

1. Sunucuyu başlat: `.venv\Scripts\uvicorn.exe app.api.main:app --reload` → `http://127.0.0.1:8000/` (ve `/docs`).
2. **Canlı Kur Şeridi:** Binance'den gelen anlık `BTC/TRY`, `ETH/TRY`, `USDT/TRY` fiyatlarını göster.
3. **Hesap Aç & TRY Yatır:** `100.000 TRY` yatır (`#2 FiatDeposited`).
4. **Piyasa Alımı:** Canlı kurdan `0.01 BTC` al; Event Store'da `#3 MarketOrderExecuted` ve ayrı `#4 FeeCharged` olaylarını göster.
5. **Limit Emri & Kilitli Bakiye:** `BTC/TRY` limit alış emri ver → Cüzdan tablosunda `TRY` **Kilitli (Locked)** tutarını göster → **İptal Et** (kilit çözülsün) veya yeni emir açıp **Emri Eşleştir** ile tek tıkla doldur.
6. **Zaman Makinesi (Replay):** Event Store tablosunda `#2`, `#3`, `#5` satırlarına tıklayarak geçmiş anlardaki tüm coin bakiyelerinin olaylardan sıfırdan nasıl yeniden hesaplandığını canlı göster.
