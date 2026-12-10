# Event Sourcing Tabanlı Finansal İşlem Takip Sistemi

Kerim Yasin Çağlar

Aşağıdaki başlıklar projenin kimliğini, kapsamını ve demoda gösterilen akışı özetler. Dosya dosya kod gezisi [docs/INCELEME.md](docs/INCELEME.md), ödev tanımı [docs/BRIEF.md](docs/BRIEF.md).

## Kısa açıklama

Hesap durumu veritabanında saklanmaz. Bakiye, sahip ve para birimi, hesaba ait olay dizisi baştan oynatılarak her sorguda yeniden hesaplanır.

## Kapsam

1. Hesap açma
2. Para yatırma ve para çekme
3. Olayların event store'a kalıcı yazılması
4. Bakiyenin olay dizisinden hesaplanması
5. Hesabın olay geçmişinin listelenmesi
6. Geçmiş bir andaki bakiye (time travel) ve her 50 olayda bir snapshot

## Event'ler

İsimler geçmiş zamanlıdır. Tanım `app/domain/events.py` içindedir.

- `AccountOpened` — hesap açıldı
- `MoneyDeposited` — para yatırıldı
- `MoneyWithdrawn` — para çekildi

## API uçları

| Metot | Yol |
|---|---|
| POST | `/accounts` |
| POST | `/accounts/{id}/deposit` |
| POST | `/accounts/{id}/withdraw` |
| GET | `/accounts/{id}/balance` |
| GET | `/accounts/{id}/events` |

Geçmiş bakiye aynı bakiye ucuna `?as_of=` eklenerek sorulur. Swagger: [http://localhost:8000/docs](http://localhost:8000/docs).

## Veri saklama

Kalıcı kayıt PostgreSQL'dedir. Tablolar `events` (append-only olay deposu) ve `snapshots` (her 50 olayda bir ara kopya). ORM yoktur; tutar `NUMERIC` / JSON içinde string olarak durur, kodda `Decimal` kullanılır.

`DATABASE_URL` tanımlı değilse (birim testleri ve veritabanısız yerel çalıştırma) aynı arayüzün bellek içi hali kullanılır. Arayüzdeki hesap listesi yalnızca tarayıcının `localStorage` kaydıdır; bakiye oradan okunmaz.

## Demo'da gösterilecekler

`docker compose up --build` sonrası [http://localhost:8000/](http://localhost:8000/).

1. Yeni hesap açma. Bakiye 0, versiyon 1.
2. Para yatırma (`100.00`) ve para çekme (`40.00`). Bakiye olaylardan `60.00` olur.
3. Bakiyeden büyük çekim. İstek reddedilir, olay tablosuna satır eklenmez.
4. Olay geçmişi tablosu: her satır bir event, yandaki bakiye o ana kadarki replay.
5. Tabloda bir satıra tıklayarak o andaki bakiye (time travel).
6. Swagger üzerinden aynı uçların cevabı. İstenirse `events` ve `snapshots` tabloları.

Dosya dosya açıklama, hata kodları ve çalıştırma komutları bu başlıkların altında devam eder.

## Ne teslim edildi

| Konu | Kodda yeri |
|---|---|
| Hesap açma, para yatırma, para çekme | `app/domain/account.py`, `POST /accounts` ve alt yolları |
| Olayların PostgreSQL'e yalnızca eklenerek yazılması | `events` tablosu, `app/infrastructure/event_store.py` |
| Bakiyenin olaylardan hesaplanması | `Account.from_history` ve `apply` |
| Hesabın olay geçmişi | `GET /accounts/{id}/events` |
| Time travel: geçmiş bir andaki bakiye | `GET /accounts/{id}/balance?as_of=` |
| Snapshot: her 50 olayda bir ara kopya | `snapshots` tablosu, `app/infrastructure/snapshot_store.py` |
| Optimistic concurrency | `UNIQUE (aggregate_id, version)` → HTTP 409 |
| Web arayüzü | `app/api/static/index.html`, `GET /` |
| Birim, API ve PostgreSQL testleri; GitHub Actions | `tests/`, `.github/workflows/ci.yml` |

Ödev tanımındaki zorunlu MVP bunlarla birlikte duruyor. Aynı tanımdaki iki ek başlık da var: time travel ve snapshot. Ayrı bir okuma tablosu (projection) ve hesaplar arası transfer bu teslimde yok; güncel bakiye her sorguda replay ile üretilir.

## Bir işlem nasıl akar

Komut, durumu kendisi değiştirmez. Yeni olay üretir. Kayıt event store'a aittir. Durum ancak `apply` ile kurulur.

```mermaid
sequenceDiagram
  participant API
  participant Handler
  participant Account
  participant EventStore
  API->>Handler: para çek (tutar)
  Handler->>EventStore: bu hesabın olaylarını yükle
  EventStore-->>Handler: olay dizisi
  Handler->>Account: replay, sonra withdraw()
  Account-->>Handler: MoneyWithdrawn (bakiye henüz değişmedi)
  Handler->>EventStore: append, expected_version = mevcut versiyon
  Handler->>Account: apply(MoneyWithdrawn)
  Note over Handler,EventStore: versiyon 50'nin katına gelince snapshots tablosuna INSERT
```

Aynı hesaba iki istek aynı `expected_version` ile yazmaya kalkarsa biri `UNIQUE (aggregate_id, version)` yüzünden reddedilir ve API `409` döner. Event store'a yazma yalnızca `INSERT` ile yapılır.

## İş kuralları

- Tutar sıfırdan büyük, sonlu bir `Decimal` olmalı. JSON'da tutar string taşınır (`"100.00"`).
- Bakiye negatife düşemez. Çekim bakiyeyi aşarsa olay yazılmaz.
- Açılmamış hesapta yatırma veya çekme yapılamaz.
- Aynı hesap ikinci kez açılamaz.

| Durum | HTTP | Domain hatası |
|---|---|---|
| Hesap yok | 404 | `AccountNotFound` |
| Tutar veya para birimi geçersiz | 422 | `InvalidAmount` (Pydantic de 422 verir) |
| Yetersiz bakiye | 400 | `InsufficientFunds` |
| Hesap zaten açık veya versiyon çakışması | 409 | `AccountAlreadyExists`, `ConcurrencyError` |

Eşleme `app/api/main.py` içindeki `ERROR_STATUS` sözlüğündedir.

## Olaylar

Hepsi `frozen` dataclass, isimleri geçmiş zamanlı (`app/domain/events.py`):

- `AccountOpened(account_id, owner, currency)` — versiyon 1, bakiye 0
- `MoneyDeposited(account_id, amount, description)`
- `MoneyWithdrawn(account_id, amount, description)`

Örnek: aç → 100.00 yatır → 40.00 çek. Olaylar sırayla `0 + 100.00 − 40.00` oynatılır, bakiye `60.00`, versiyon `3` olur. 100.00 çekilmek istenirse bakiye yetmez, dördüncü olay yazılmaz.

## Time travel ve snapshot

`GET /accounts/{id}/balance?as_of=2026-12-09T12:00:00Z` yalnızca `occurred_at` değeri bu ana kadar olan olayları oynatır. Saat dilimi yazılmazsa UTC kabul edilir. Bu sorguda snapshot kullanılmaz; ara kopya istenen andan sonra alınmış olabilir. O an hesap henüz yoksa `404`.

Snapshot, yüklemeyi kısaltmak içindir. Her 50 olayda bir (`SNAPSHOT_EVERY`) hesabın o versiyondaki kopyası `snapshots` tablosuna eklenir. Sonraki okuma son snapshot'tan başlar, yalnızca ondan sonraki olayları oynatır. Sonuç, baştan replay ile aynıdır; testler bunu karşılaştırır.

## Arayüzde ne görülür

`GET /` tek sayfalık arayüzü açar (`app/api/static/index.html`).

- Soldan hesap açılır. Sahip adı ve TRY / USD / EUR seçilir.
- Sağda güncel bakiye API'den gelir. Sayfadaki notun dediği gibi bakiye kolonu yoktur.
- Yatır ve Çek aynı tutar kurallarına gider. Hata ekranın köşesinde HTTP koduyla görünür.
- Alttaki tablo event store'daki olaylardır. Satırdaki bakiye, tarayıcının aynı olayları sırayla toplamasıdır.
- Bir satıra tıklamak veya tarih seçmek `balance?as_of=` çağırır. Seçilen andan sonraki olaylar soluk çizilir.

Sunucuda "tüm hesaplar" tablosu yok. Soldaki liste, bu tarayıcının açtığı hesap kimliklerini `localStorage` içinde tutar. Sayfa yenilenince kimlikler durur, bakiye ve olaylar yeniden API'den istenir. Kayıt PostgreSQL'deki `events` satırlarıdır.

## Kod haritası

```
app/
  domain/            Framework yok. Event, Account, hatalar
  application/       Komut, handler, EventStore / SnapshotStore arayüzleri
  infrastructure/    PostgreSQL, bellek içi store, JSON eşleme, SQL şema
  api/               FastAPI, şemalar, arayüz
tests/               Domain, handler, API, snapshot, time travel, PostgreSQL
docs/BRIEF.md        Ödev tanımı
docs/INCELEME.md     Dosya dosya inceleme
```

Bağımlılık yönü: `api` → `application` → `domain`, `infrastructure` → `domain`. Domain PostgreSQL veya FastAPI import etmez.

`DATABASE_URL` varsa açılışta şema kurulur ve PostgreSQL store kullanılır. Yoksa bellek içi store kullanılır; birim testleri veritabanı istemez.

Ayrıntılı dosya açıklaması: [docs/INCELEME.md](docs/INCELEME.md).

## API

| Metot | Yol | Gövde / sorgu | Sonuç |
|---|---|---|---|
| POST | `/accounts` | `owner`, `currency` | 201, bakiye 0, versiyon 1 |
| POST | `/accounts/{id}/deposit` | `amount`, `description` | güncel hesap |
| POST | `/accounts/{id}/withdraw` | `amount`, `description` | güncel hesap |
| GET | `/accounts/{id}/balance` | isteğe bağlı `as_of` | bakiye, versiyon |
| GET | `/accounts/{id}/events` | — | olay listesi |

Swagger bu tabloyu dener: `/docs`.

## Çalıştırma

Docker:

```powershell
docker compose up --build
```

Şema (`events`, `snapshots`) uygulama açılışında oluşur. PostgreSQL host makinede `5434` portundadır. Veriyi silmek için `docker compose down -v`.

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

Bağımlılıklar `requirements.txt` içinde sürüme sabitlenmiştir (Python 3.12, FastAPI, Pydantic v2, psycopg 3, pytest). ORM yoktur.
