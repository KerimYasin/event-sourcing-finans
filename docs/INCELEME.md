# İnceleme Rehberi

Bu dosya GitHub ağacında bir klasöre veya dosyaya tıklanınca orada ne bulunduğunu anlatır. Özet [README](../README.md), mimari kurallar [MIMARI_KURALLAR.md](MIMARI_KURALLAR.md), ödev tanımı [BRIEF.md](BRIEF.md).

Hesap ve portföy durumu veritabanında doğrudan güncellenmez. `Account` nesnesi her komutta olay dizisinden kurulur, komut yeni olay(lar) üretir, olaylar append-only yazılır, sonra `apply` ile durum ilerler.

## `app/domain/` — kurallar

Saf Python. FastAPI, Pydantic, httpx ve PostgreSQL import edilmez.

| Dosya | Ne işe yarar |
|---|---|
| `events.py` | 9 değiştirilemez (`frozen=True`) domain event (`AccountOpened`, `MoneyDeposited`, `MoneyWithdrawn`, `FiatDeposited`, `MarketOrderExecuted`, `LimitOrderPlaced`, `OrderFilled`, `OrderCancelled`, `FeeCharged`) ve depolanmış olay zarfı `StoredEvent`. |
| `models.py` | Desteklenen varlıklar (`TRY`, `USDT`, `BTC`, `ETH`), pariteler (`BTC/TRY`, `ETH/TRY`, `USDT/TRY`, `BTC/USDT`, `ETH/USDT`), `AssetBalance` (`available`, `locked`), `LimitOrder`, `OrderSide`, `OrderStatus`. |
| `account.py` | `Account` aggregate. Komut metotları (`open`, `deposit`, `withdraw`, `deposit_fiat`, `execute_market_order`, `place_limit_order`, `fill_limit_order`, `cancel_limit_order`) yalnızca yeni olay listesi döndürür; durumu doğrudan değiştirmez. Durum yalnızca `apply` ile ilerler. `from_history`, `replay_steps` ve `from_snapshot` burada bulunur. |
| `errors.py` | `AccountNotFound`, `AccountAlreadyExists`, `InvalidAmount`, `InsufficientFunds`, `ConcurrencyError`, `UnsupportedAsset`, `UnsupportedPair`, `InvalidOrderSide`, `InvalidOrderPrice`, `InvalidFillQuantity`, `OrderNotFound`, `OrderNotActive`, `PriceUnavailable`. HTTP kodları burada yoktur; API katmanı çevirir. |

`apply` eşlemesi:

- `AccountOpened` → sahip, para birimi, 4 varlık için sıfır `available`/`locked`, `is_open=True`
- `MoneyDeposited` / `MoneyWithdrawn` → ana para biriminin `available` bakiyesini artır/azalt
- `FiatDeposited` → ilgili varlığın `available` bakiyesini artır
- `MarketOrderExecuted` → alınan varlığın `available` bakiyesini artır, verilen varlığın `available` bakiyesini düş
- `LimitOrderPlaced` → gerekli varlık tutarını `available` → `locked` taşı, açık emri kaydet
- `OrderFilled` → kilitli tutarı çöz, fiyat iyileştirmesi varsa fazla kilitlenen kısmı `available`'a iade et, alınan varlığı ekle, emrin kalan miktarını/durumunu güncelle
- `OrderCancelled` → emri `CANCELLED` yap ve kalan kilitli tutarı `locked` → `available` iade et
- `FeeCharged` → ilgili varlığın `available` bakiyesinden komisyonu düş

Versiyon her `apply` çağrısında bir artar. İlk olay versiyon 1'dir.

## `app/application/` — yükle, komut, kaydet

| Dosya | Ne işe yarar |
|---|---|
| `commands.py` | `OpenAccount`, `Deposit`, `Withdraw`, `DepositFiat`, `ExecuteMarketOrder`, `PlaceLimitOrder`, `FillLimitOrder`, `CancelLimitOrder`. |
| `ports.py` | `EventStore`, `SnapshotStore` ve `PriceFeed` (`PriceQuote`) protokolleri. Handler somut veritabanını veya dış borsa istemcisini bilmez. |
| `handlers.py` | `AccountHandlers`. `_load` → komut metodu → `_save`. Ayrıca canlı fiyatla açık limit emirlerini eşleştiren `match_open_orders`, geçmiş/versiyon sorgulayan `get_account` ve adım adım tekrar oynatan `replay_timeline`. |

`_save` sırası:

1. Kayıttan hemen önceki versiyon `expected_version` olur.
2. `store.append` olayları (ör. `MarketOrderExecuted` + `FeeCharged`) atomik olarak bu versiyondan sonraya yazar.
3. Yazılan olaylar `apply` ile hesaba uygulanır.
4. Yeni versiyon 50'nin katını geçtiyse (`SNAPSHOT_EVERY`) çoklu varlık ve açık emir snapshot'ı eklenir.

`get_account(id, as_of, up_to_version)` time travel girişidir. `as_of` veya `up_to_version` doluysa `_load` snapshot'ı atlar ve olayları baştan oynatır.

## `app/infrastructure/` — kalıcılık ve piyasa fiyatı

| Dosya | Ne işe yarar |
|---|---|
| `schema.sql` | `events` ve `snapshots` tabloları. Uygulama açılışında `init_schema` bunu çalıştırır. |
| `event_store.py` | `PostgresEventStore`. Yazma tek `INSERT`; `UPDATE` / `DELETE` yok. `as_of` ve `up_to_version` filtreleri desteklenir. |
| `snapshot_store.py` | `PostgresSnapshotStore`. `INSERT ... ON CONFLICT DO NOTHING`. Çoklu varlık bakiyeleri ve emir durumları JSONB içinde string `Decimal` olarak saklanır. |
| `mapper.py` | Event ↔ JSON. Tüm `Decimal` ve `UUID` alanları payload'da string olarak saklanır, okurken `Decimal`/`UUID` tipine geri döner (asla `float` kullanılmaz). |
| `price_feed.py` | `CompositePriceFeed` ve `StaticPriceFeed`. Birincil olarak **Binance Public API**, hata halinde **BtcTurk Public API**, her ikisi de erişilemezse TTL önbellek ve statik yedek fiyat döner. |
| `in_memory.py` | `DATABASE_URL` yokken ve birim testlerinde kullanılan bellek içi store. Aynı optimistic concurrency kontrolünü thread kilidiyle sağlar. |
| `db.py` | Bağlantı ve `DATABASE_URL` okuma. |

`events` satırı: `event_id` (tekil), `aggregate_id`, `version`, `event_type`, `payload` (JSONB), `occurred_at`. `UNIQUE (aggregate_id, version)` aynı versiyonun iki kez yazılmasını engeller (`ConcurrencyError` → HTTP 409).

## `app/api/` — HTTP ve arayüz

| Dosya | Ne işe yarar |
|---|---|
| `main.py` | `create_app`. `DATABASE_URL` varsa Postgres store ve şema, yoksa bellek içi store. `DomainError` → HTTP eşlemesi (`ERROR_STATUS`). `GET /` arayüzü verir. |
| `routes.py` | Piyasa fiyatları (`/market/prices`), hesap yönetimi, yatırma/çekme, market/limit emirleri, eşleştirme/doldurma/iptal, bakiye, replay ve olay geçmişi uçları. |
| `schemas.py` | Pydantic v2 istek/yanıt modelleri. Tutar, miktar ve fiyat alanları `Decimal` olarak doğrulanır. |
| `static/index.html` | Tek sayfalık web arayüzü: çoklu varlık cüzdanı (kullanılabilir/kilitli), canlı Binance/BtcTurk fiyatları, market & limit emir formu, açık emirler tablosu, olay geçmişi ve adım adım **Replay / Time Travel** görünümü. |

## `tests/` — ne kanıtlanır

PostgreSQL gerekmeyen testler `pytest -v` ile koşar. `tests/integration/` altındaki testler `DATABASE_URL` tanımlıysa gerçek PostgreSQL üzerinde çalışır. GitHub Actions (`.github/workflows/ci.yml`) Postgres 17 servisiyle tüm test paketini çalıştırır.

| Dosya | Baktığı yer |
|---|---|
| `test_account.py` | Temel hesap replay, komutların durumu mutasyona uğratmaması, yetersiz bakiye, geçersiz tutar, event değişmezliği. |
| `test_handlers.py` | Handler akışı, başarısız işlemde olay yazılmaması, versiyon çakışmasında `ConcurrencyError`. |
| `test_event_store.py` | Tüm 9 event tipi için mapper gidiş-dönüş (Decimal hassasiyeti) ve bellek içi store versiyon kontrolü. |
| `test_api.py` | Temel hesap uçları, hata kodları (404, 422, 400) ve arayüz sunumu. |
| `test_trading_domain.py` | Çoklu varlık cüzdanı, market/limit emirleri, bakiye kilitleme, kısmi/tam eşleşme, fiyat iyileştirmesi, iptal ve komisyon (`FeeCharged`). |
| `test_trading_api.py` | Uçtan uca kripto borsa API akışı, `/market/prices`, market/limit emirleri, `/orders/match`, `/fill`, `/cancel`. |
| `test_price_feed.py` | Binance birincil, BtcTurk ikincil fallback, TTL önbellek, statik fallback ve `float` kullanılmadan `Decimal` ayrıştırma. |
| `test_time_travel.py` | `as_of` ve `up_to_version` ile geçmiş bakiye, açılıştan önce 404, geçersiz tarih 422. |
| `test_replay_rebuild.py` | Olay dizisinden sıfırdan portföy yeniden kurma ve `/replay` adım adım bakiye doğrulaması. |
| `test_snapshot.py` | Çoklu varlık ve açık emir snapshot'larının tam replay ile birebir aynı sonucu vermesi, 50 olayda bir kopya alınması. |
| `integration/test_concurrency.py` | Postgres'te eski versiyon reddi, gidiş-dönüş, eşzamanlı isteklerden birinin 409 alması. |
| `integration/test_time_travel_pg.py` | Postgres'te `as_of` filtresinin `occurred_at` üzerinden çalışması. |
| `integration/test_snapshot_pg.py` | Postgres'te snapshot ile tam replay'in aynı sonucu vermesi. |
| `integration/test_replay_rebuild_pg.py` | Postgres'te tam kripto alım-satım akışı sonrası olaylardan sıfırdan replay doğrulaması. |

## Kökteki diğer dosyalar

| Dosya | Ne işe yarar |
|---|---|
| `docker-compose.yml` | `db` (Postgres 17, host portu 5434) ve `app` (8000). Şema uygulama açılışında kurulur. |
| `Dockerfile` | Python 3.12-slim, `uvicorn app.api.main:app`. |
| `requirements.txt` | Sürümler `==` ile sabit (`fastapi`, `uvicorn`, `pydantic`, `psycopg`, `httpx`, `pytest`). |
| `pytest.ini` | Pytest ayarı. |
| `.env.example` | Yerel varsayılanlar (`finance` / port `5434` ve fiyat servisi ayarları). Gerçek `.env` repoda yoktur. |
| `.github/workflows/ci.yml` | Her push ve pull request'te Postgres 17 ile tüm testler. |

## Kısa demo (Swagger veya arayüz)

1. `POST /accounts` gövdesi `{"owner": "Ayse", "currency": "TRY"}` → bakiye 0, versiyon 1.
2. `POST /accounts/{id}/fiat/deposit` gövdesi `{"asset": "TRY", "amount": "100000.00"}` → `TRY` kullanılabilir bakiye `100000.00`.
3. `GET /market/prices` → Binance / BtcTurk üzerinden anlık `BTC/TRY`, `ETH/TRY`, `USDT/TRY` fiyatları.
4. `POST /accounts/{id}/orders/market` ile `BTC/TRY` alımı → `MarketOrderExecuted` + `FeeCharged` olayları yazılır.
5. `POST /accounts/{id}/orders/limit` ile limit emri açma → gerekli tutar `locked` bakiyeye geçer; `/fill` veya `/cancel` ile sonuçlanır.
6. `GET /accounts/{id}/replay?up_to_version=2` veya arayüzdeki **Replay** sekmesi → tüm olaylar baştan oynatılarak geçmiş bakiye doğrulanır.
