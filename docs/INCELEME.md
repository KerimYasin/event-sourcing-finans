# İnceleme rehberi

Bu dosya GitHub ağacında bir klasöre veya dosyaya tıklanınca orada ne bulunduğunu anlatır. Özet [README](../README.md), ödev tanımı [BRIEF.md](BRIEF.md).

Hesap durumu saklanmaz. `Account` nesnesi her komutta olay dizisinden kurulur, komut yeni olay üretir, olay append-only yazılır, sonra `apply` ile durum ilerler.

## `app/domain/` — kurallar

Saf Python. FastAPI, Pydantic ve PostgreSQL import edilmez.

| Dosya | Ne işe yarar |
|---|---|
| `events.py` | `AccountOpened`, `MoneyDeposited`, `MoneyWithdrawn`. `frozen=True`: üretildikten sonra alan değişmez. `StoredEvent` depoya yazılmış olayın kimliği, versiyonu ve `occurred_at` değeridir. |
| `account.py` | Aggregate. `open`, `deposit`, `withdraw` yalnızca olay listesi döndürür; `balance` bu metotların içinde artmaz veya azalmaz. Durum `apply` ile değişir. `from_history` olayları baştan oynatır. `from_snapshot` ara kopyadan devam eder. |
| `errors.py` | `AccountNotFound`, `AccountAlreadyExists`, `InvalidAmount`, `InsufficientFunds`, `ConcurrencyError`. HTTP kodu burada yoktur; API katmanı çevirir. |

`apply` eşlemesi:

- `AccountOpened` → sahip, para birimi, `is_open=True`
- `MoneyDeposited` → bakiyeye ekle
- `MoneyWithdrawn` → bakiyeden düş

Versiyon her `apply` çağrısında bir artar. İlk olay versiyon 1'dir.

Komut öncesi kontroller:

- Hesap zaten açıksa `AccountAlreadyExists`
- Tutar `Decimal` değilse, sonsuzsa veya `<= 0` ise `InvalidAmount`
- Hesap açık değilse `AccountNotFound`
- Çekim bakiyeden büyükse `InsufficientFunds` (olay üretilmez)

## `app/application/` — yükle, komut, kaydet

| Dosya | Ne işe yarar |
|---|---|
| `commands.py` | `OpenAccount`, `Deposit`, `Withdraw`. Kullanıcının niyeti; henüz olay değildir. |
| `ports.py` | `EventStore` ve `SnapshotStore` protokolleri. Handler somut veritabanını bilmez. |
| `handlers.py` | `AccountHandlers`. `_load` → komut metodu → `_save`. |

`_save` sırası:

1. Kayıttan hemen önceki versiyon `expected_version` olur.
2. `store.append` olayları bu versiyondan sonraya yazar.
3. Yazılan olaylar `apply` ile hesaba uygulanır.
4. Yeni versiyon 50'nin katını geçtiyse (`SNAPSHOT_EVERY`) snapshot eklenir.

`get_account(id, as_of)` time travel girişidir. `as_of` doluysa `_load` snapshot'ı atlar ve `store.load(..., as_of=...)` ile o ana kadarki olayları baştan oynatır. `get_history` aynı hesabın tüm `StoredEvent` listesini döner; olay yoksa 404.

## `app/infrastructure/` — kalıcılık

| Dosya | Ne işe yarar |
|---|---|
| `schema.sql` | `events` ve `snapshots`. Uygulama açılışında `init_schema` bunu çalıştırır. |
| `event_store.py` | `PostgresEventStore`. Yazma tek `INSERT`. `UPDATE` / `DELETE` yok. |
| `snapshot_store.py` | `PostgresSnapshotStore`. `INSERT ... ON CONFLICT DO NOTHING`. Aynı versiyonun kopyası ikinci kez yazılmaz. |
| `mapper.py` | Event ↔ JSON. `Decimal` ve `UUID` payload'da string olur, okurken tipe geri döner. |
| `in_memory.py` | `DATABASE_URL` yokken ve testlerde kullanılan store. Aynı versiyon kontrolü, thread kilidiyle. |
| `db.py` | Bağlantı ve `DATABASE_URL` okuma. |

`events` satırı: `event_id` (tekil), `aggregate_id`, `version`, `event_type`, `payload` (JSONB), `occurred_at`. `UNIQUE (aggregate_id, version)` aynı versiyonun iki kez yazılmasını engeller.

`append` önce `MAX(version)` okur. Bu değer `expected_version` değilse `ConcurrencyError`. Eşitse insert edilir. İki işlem araya girerse veritabanı unique ihlali yine `ConcurrencyError` olur. API bunu `409` yapar.

`load` filtresi: `version > after_version` ve, `as_of` verildiyse, `occurred_at <= as_of`. Sıra versiyona göredir.

Snapshot state'i: `owner`, `currency`, `balance` (string), `is_open`. Okunan en yüksek versiyonlu satır kullanılır. Güncel bakiye sorgusu bu kopyadan devam edip yalnızca sonraki olayları oynatır. Time travel bu kopyayı kullanmaz.

## `app/api/` — HTTP ve arayüz

| Dosya | Ne işe yarar |
|---|---|
| `main.py` | `create_app`. `DATABASE_URL` varsa Postgres store ve şema, yoksa bellek içi store. `DomainError` → HTTP. `GET /` arayüzü verir, Swagger şemasına girmez. |
| `routes.py` | Beş hesap ucu. Kimlik sunucuda `uuid4()` ile üretilir. `as_of` saat dilimsizse UTC yapılır. |
| `schemas.py` | Pydantic v2. `amount` `Decimal`, `gt=0`, en fazla 2 kuruş basamağı. `currency` üç büyük harf. |
| `static/index.html` | Demo arayüzü. Aşağıda. |

Uçlar:

- `POST /accounts` → 201
- `POST /accounts/{id}/deposit`
- `POST /accounts/{id}/withdraw`
- `GET /accounts/{id}/balance?as_of=`
- `GET /accounts/{id}/events`

## `app/api/static/index.html` — demo ekranı

Tek HTML dosyası, ayrı frontend projesi yok. Çağrılar yukarıdaki API'ye gider.

- Hesap aç, yatır, çek.
- Büyük bakiye rakamı `GET /balance` cevabıdır.
- Olay tablosu `GET /events` cevabıdır. "Bakiye (replay)" sütunu tarayıcının aynı olayları toplamasıdır; sunucu bu sütunu saklamaz.
- Satıra tıklamak veya tarih seçmek `balance?as_of=` ister. Cevaptaki versiyondan sonraki satırlar soluk olur.
- Soldaki hesap listesi `localStorage` anahtarı `es-finans-accounts` içindedir. Sunucuda hesap listesi tablosu yoktur. Başka bir tarayıcı listeyi görmez; olaylar PostgreSQL'de durur.

## `tests/` — ne kanıtlanır

PostgreSQL gerekmeyenler `pytest -v` ile koşar. `tests/integration/` ancak `DATABASE_URL` varken gerçek Postgres'e gider. GitHub Actions (`.github/workflows/ci.yml`) Postgres 17 servisiyle tüm dosyaları çalıştırır.

| Dosya | Baktığı yer |
|---|---|
| `test_account.py` | Replay aynı bakiyeyi kurar. Komut metodu durumu değiştirmez. İkinci açılış, yetersiz bakiye, geçersiz tutar, açılmamış hesap, event'in değişmezliği. |
| `test_handlers.py` | Akış olayları yazar. Yetersiz bakiyede hiçbir satır eklenmez. Eski versiyonla yazma `ConcurrencyError`. |
| `test_event_store.py` | Mapper gidiş-dönüş. Bellek içi store'un ekleme ve versiyon reddi. |
| `test_api.py` | Uçtan uca HTTP. 404, 422, 400. Kök yol arayüzü döner. |
| `test_time_travel.py` | `as_of` ile ara bakiye, açılıştan önce 404, `as_of` yokken güncel bakiye, bozuk tarih 422. |
| `test_snapshot.py` | Snapshot ile tam replay aynı durum. 50 olayda bir kopya. Yükleme snapshot'tan sonraki olayları okur. `as_of` snapshot'ı yok sayar. |
| `integration/test_concurrency.py` | Postgres'te eski versiyon reddi, gidiş-dönüş, eşzamanlı isteklerden birinin 409 alması. |
| `integration/test_time_travel_pg.py` | `as_of` filtresinin `occurred_at` üzerinden çalışması. |
| `integration/test_snapshot_pg.py` | Postgres'te snapshot ile tam replay'in aynı sonucu vermesi. |

## Kökteki diğer dosyalar

| Dosya | Ne işe yarar |
|---|---|
| `docker-compose.yml` | `db` (Postgres 17, host portu 5434) ve `app` (8000). Şema SQL'i compose'ta değil, uygulama açılışında kurulur. |
| `Dockerfile` | Python 3.12, `uvicorn app.api.main:app`. |
| `requirements.txt` | Sürümler `==` ile sabit. |
| `pytest.ini` | Pytest ayarı. |
| `.env.example` | Yerel varsayılanlar (`finance` / port `5434`). Gerçek `.env` repoda yoktur. |
| `.github/workflows/ci.yml` | Her push ve pull request'te test. |

## Kısa demo (Swagger veya arayüz)

1. `POST /accounts` gövdesi `{"owner": "Ayse", "currency": "TRY"}`. Cevap: bakiye `0`, versiyon `1`.
2. `POST /accounts/{id}/deposit` gövdesi `{"amount": "100.00", "description": "maas"}`. Bakiye `100.00`, versiyon `2`.
3. `POST .../withdraw` gövdesi `{"amount": "40.00", "description": "market"}`. Bakiye `60.00`, versiyon `3`.
4. `{"amount": "100.00"}` ile çekim: `400`, detay yetersiz bakiye. `GET /events` hâlâ 3 olay döner.
5. Yatırma olayının `occurred_at` değeriyle `GET /balance?as_of=...`: bakiye `100.00`, versiyon `2`.

Arayüzde 5. adım, tabloda yatırma satırına tıklamaktır.
