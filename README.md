# Event Sourcing Tabanlı Finansal ve Kripto İşlem Takip Sistemi

Kerim Yasin Çağlar

Aşağıdaki başlıklar projenin kimliğini, kapsamını ve demoda gösterilen akışı özetler. Dosya dosya kod gezisi [docs/INCELEME.md](docs/INCELEME.md), mimari kurallar [docs/MIMARI_KURALLAR.md](docs/MIMARI_KURALLAR.md), ödev tanımı [docs/BRIEF.md](docs/BRIEF.md).

## Kısa açıklama

Hesap ve portföy durumu veritabanında doğrudan güncellenmez. Tüm varlık bakiyeleri (`TRY`, `USDT`, `BTC`, `ETH` — kullanılabilir ve emirde kilitli tutarlar dahil), açık emirler, sahip ve para birimi bilgileri, hesaba ait olay dizisi baştan oynatılarak (**replay**) her sorguda yeniden hesaplanır.

## Kapsam

1. Hesap açma ve listeleme
2. Çoklu varlık bakiye yönetimi (`TRY`, `USDT`, `BTC`, `ETH` — kullanılabilir ve kilitli bakiyeler)
3. Para yatırma, para çekme ve varlık bazlı bakiye yükleme (`fiat/deposit`)
4. Canlı piyasa fiyatı servisi (`BTC/TRY`, `ETH/TRY`, `USDT/TRY`, `BTC/USDT`, `ETH/USDT`)
5. Piyasa (market) ve limit emri oluşturma, kısmi/tam eşleştirme (`fill` / `match`), iptal (`cancel`) ve komisyon (`FeeCharged`) kesintisi
6. Olayların Event Store'a append-only olarak kalıcı yazılması ve optimistic concurrency kontrolü
7. Geçmiş bir andaki veya belirli bir versiyondaki bakiye (**time travel**), adım adım olay tekrar oynatma doğrulaması (`/replay`) ve her 50 olayda bir **snapshot**

## Borsa Analizi (Binance & BtcTurk Uyarlaması)

Sistem tasarlanırken **Binance** ve **BtcTurk**'ün spot işlem ve cüzdan mekanikleri incelenmiş ve aşağıdaki kurallar Event Sourcing mimarisine uyarlanmıştır:

- **Canlı Kur ve Yedeklilik:** Anlık parite fiyatları birincil olarak **Binance Public API** (`/api/v3/ticker/price`), erişim sorunu halinde **BtcTurk Public API** (`/api/v2/ticker`) üzerinden çekilir; iki servisin de yanıt vermemesi durumunda TTL önbellek ve statik yedek kur devreye girer (`app/infrastructure/price_feed.py`).
- **Kullanılabilir / Kilitli Bakiye (`Available` / `Locked`):** Limit emri verildiğinde (`LimitOrderPlaced`) tutar bakiyeden silinmez; emir eşleşene (`OrderFilled`) veya iptal edilene (`OrderCancelled`) kadar kilitli tutulur.
- **Kısmi Eşleşme, Fiyat İyileştirmesi ve Komisyon:** Emirler kısmen doldurulabilir, limit fiyattan daha iyi bir fiyatta eşleşme gerçekleştiğinde fiyat iyileştirmesi (*price improvement*) ile fazla kilitlenen tutar iade edilir ve işlem komisyonları ayrı birer `FeeCharged` olayı olarak kaydedilir.

## Event'ler

Tüm olaylar `frozen=True` (değiştirilemez) dataclass olarak tanımlanır ve geçmiş zamanlıdır (`app/domain/events.py`):

- `AccountOpened` — hesap açıldı
- `MoneyDeposited` — hesaba ana para biriminden para yatırıldı
- `MoneyWithdrawn` — hesaptan ana para biriminden para çekildi
- `FiatDeposited` — belirli bir varlığa (`TRY`/`USDT`/`BTC`/`ETH`) bakiye yatırıldı
- `MarketOrderExecuted` — piyasa emri anlık fiyattan gerçekleştirildi
- `LimitOrderPlaced` — limit emri açıldı ve gerekli bakiye kilitlendi
- `OrderFilled` — açık limit emri kısmen veya tamamen eşleşti
- `OrderCancelled` — açık/kısmi limit emri iptal edildi ve kilitli tutar serbest bırakıldı
- `FeeCharged` — alım-satım veya emir eşleşmesi komisyonu kesildi

## API uçları

| Metot | Yol | Sorgu / Açıklama |
|---|---|---|
| GET | `/market/prices` | Binance / BtcTurk kaynaklı anlık piyasa fiyatları |
| GET | `/accounts` | Kayıtlı hesapları listele |
| POST | `/accounts` | Yeni hesap aç (`owner`, `currency`) |
| POST | `/accounts/{id}/deposit` | Ana para biriminden para yatır |
| POST | `/accounts/{id}/withdraw` | Ana para biriminden para çek |
| POST | `/accounts/{id}/fiat/deposit` | Belirli varlığa (`TRY`/`USDT`/`BTC`/`ETH`) bakiye yatır |
| POST | `/accounts/{id}/orders/market` | Piyasa (market) alım/satım emri ver |
| POST | `/accounts/{id}/orders/limit` | Limit alım/satım emri aç (bakiye kilitler) |
| GET | `/accounts/{id}/orders` | Hesabın açık/tamamlanmış/iptal edilmiş emirlerini listele |
| POST | `/accounts/{id}/orders/match` | Açık limit emirlerini güncel piyasa fiyatına göre eşleştir |
| POST | `/accounts/{id}/orders/{order_id}/fill` | Belirli bir limit emrini kısmen veya tamamen doldur |
| POST | `/accounts/{id}/orders/{order_id}/cancel` | Açık limit emrini iptal et ve kilitli bakiyeyi çöz |
| GET | `/accounts/{id}/balance` | Güncel veya `?as_of=` / `?up_to_version=` ile geçmiş bakiye ve portföy |
| GET | `/accounts/{id}/replay` | Olayları baştan oynatarak adım adım bakiye doğrulaması (`?as_of=`, `?up_to_version=`) |
| GET | `/accounts/{id}/events` | Hesabın değiştirilemez olay geçmişi (`?as_of=`, `?up_to_version=`) |

Swagger arayüzü: [http://localhost:8000/docs](http://localhost:8000/docs).

## Veri saklama ve hassasiyet

Kalıcı kayıt PostgreSQL'dedir. Tablolar `events` (append-only olay deposu) ve `snapshots` (her 50 olayda bir ara kopya). ORM yoktur.

- Tüm finansal ve kripto hesaplamalarında (miktar, fiyat, tutar, komisyon) yalnızca Python `Decimal` kullanılır; hiçbir katmanda `float` kullanılmaz.
- JSON ve veritabanı katmanlarında değerler string / `NUMERIC` olarak taşınır.
- `DATABASE_URL` tanımlı değilse (birim testleri ve veritabanısız yerel çalıştırma) aynı arayüzün bellek içi (in-memory) uygulaması kullanılır.

## Demo'da gösterilecekler

`docker compose up --build` sonrası [http://localhost:8000/](http://localhost:8000/).

1. Yeni hesap açma (versiyon 1, tüm varlık bakiyeleri 0).
2. `TRY` veya `USDT` bakiye yükleme, para çekme ve yetersiz bakiye durumunda işlemin reddedilmesi (olay tablosuna satır eklenmez).
3. Binance / BtcTurk canlı piyasa fiyatları üzerinden **Market** alım/satım emri verme ve `MarketOrderExecuted` + `FeeCharged` olaylarının oluşması.
4. **Limit** emri açma (`LimitOrderPlaced` ile bakiyenin kilitlenmesi), emri kısmen/tamamen eşleştirme (`OrderFilled`) veya iptal etme (`OrderCancelled` ile kilitli bakiyenin çözülmesi).
5. Olay geçmişi ve **Replay** ekranında tüm bakiyelerin olay dizisinden sıfırdan yeniden üretilmesi ve belirli bir ana (`?as_of=`) veya versiyona (`?up_to_version=`) dönerek (**time travel**) geçmiş bakiyeyi görme.
6. Swagger (`/docs`) üzerinden uçların test edilmesi ve PostgreSQL `events` / `snapshots` tablolarının incelenmesi.

## Bir işlem nasıl akar

Komut, durumu doğrudan değiştirmez. İş kurallarını doğrular ve yeni olay(lar) üretir. Kayıt Event Store'a aittir; durum yalnızca `apply(event)` ile kurulur.

```mermaid
sequenceDiagram
  participant API
  participant Handler
  participant Account
  participant EventStore
  API->>Handler: emir / işlem komutu
  Handler->>EventStore: hesabın olaylarını yükle
  EventStore-->>Handler: olay dizisi
  Handler->>Account: replay, sonra domain komutu
  Account-->>Handler: yeni event(ler) (durum henüz değişmedi)
  Handler->>EventStore: append(expected_version = mevcut versiyon)
  Handler->>Account: apply(event)
  Note over Handler,EventStore: versiyon 50'nin katına gelince snapshots tablosuna INSERT
```

Aynı hesaba iki eşzamanlı istek aynı `expected_version` ile yazmaya çalışırsa `UNIQUE (aggregate_id, version)` kısıtı nedeniyle biri reddedilir ve API `409 Conflict` döner.

## İş kuralları ve hata kodları

- Tutar, miktar ve fiyat sıfırdan büyük, sonlu bir `Decimal` olmalıdır.
- Kullanılabilir bakiye negatife düşemez; yetersiz bakiyede olay yazılmaz.
- Limit emri açıldığında gerekli varlık tutarı kilitlenir; iptal edildiğinde kalan kilitli tutar serbest bırakılır.
- Açılmamış hesapta işlem yapılamaz; aynı hesap ikinci kez açılamaz.

| Durum | HTTP | Domain hatası |
|---|---|---|
| Hesap veya emir yok | 404 | `AccountNotFound`, `OrderNotFound` |
| Tutar, varlık, parite, yön veya fiyat geçersiz | 422 | `InvalidAmount`, `UnsupportedAsset`, `UnsupportedPair`, `InvalidOrderSide`, `InvalidOrderPrice`, `InvalidFillQuantity` |
| Yetersiz bakiye | 400 | `InsufficientFunds` |
| Hesap zaten açık, emir aktif değil veya versiyon çakışması | 409 | `AccountAlreadyExists`, `OrderNotActive`, `ConcurrencyError` |
| Piyasa fiyatı alınamadı | 503 | `PriceUnavailable` |

Eşleme `app/api/main.py` içindeki `ERROR_STATUS` sözlüğündedir.

## Time travel, replay ve snapshot

- **Time travel:** `GET /accounts/{id}/balance?as_of=2026-12-09T12:00:00Z` veya `?up_to_version=3` yalnızca o ana/versiyona kadarki olayları oynatır. Bu sorguda snapshot kullanılmaz; o an hesap henüz yoksa `404` döner.
- **Replay doğrulama:** `GET /accounts/{id}/replay` (isteğe bağlı `?as_of=` veya `?up_to_version=`) tüm olayları baştan sona oynatarak her adımdaki bakiye değişimini, açık emirleri ve nihai durumu döndürür.
- **Snapshot:** Her 50 olayda bir (`SNAPSHOT_EVERY`) hesabın o versiyondaki çoklu varlık durumu ve emirleri `snapshots` tablosuna kaydedilir. Sonraki okuma son snapshot'tan başlar ve yalnızca ondan sonraki olayları oynatır.

## Kod haritası

```
app/
  domain/            Saf Python. Event'ler, Account aggregate, modeller, domain hataları
  application/       Komutlar, handler'lar, EventStore / SnapshotStore / PriceFeed portları
  infrastructure/    PostgreSQL ve in-memory store, Binance/BtcTurk fiyat servisi, JSON eşleme, SQL şema
  api/               FastAPI uçları, Pydantic şemaları, tek sayfalık web arayüzü (index.html)
tests/               Domain, alım-satım, fiyat servisi, replay/rebuild, snapshot, API ve PG testleri
docs/
  BRIEF.md           Ödev tanımı
  INCELEME.md        Dosya dosya inceleme rehberi
  MIMARI_KURALLAR.md Event Sourcing, Decimal ve katman kuralları
```

Bağımlılık yönü: `api` → `application` → `domain`, `infrastructure` → `domain`. `domain` katmanı framework veya veritabanı bağımlılığı içermez.

## Çalıştırma

Docker:

```powershell
docker compose up --build
```

Şema (`events`, `snapshots`) uygulama açılışında oluşur. PostgreSQL host makinede `5434` portundadır. Veriyi sıfırlamak için `docker compose down -v`.

Yerel:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Birim ve API testleri (PostgreSQL gerekmez)
pytest -v

# Entegrasyon testleri dahil
docker compose up -d db
$env:DATABASE_URL = "postgresql://finance:finance@localhost:5434/finance"
pytest -v
```

Uygulama:

```powershell
# DATABASE_URL varsa PostgreSQL, yoksa bellek içi store
uvicorn app.api.main:app --reload
```

Bağımlılıklar `requirements.txt` içinde sürüme sabitlenmiştir (Python 3.12+, FastAPI, Pydantic v2, psycopg 3, httpx, pytest). ORM yoktur.
