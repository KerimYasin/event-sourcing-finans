# Event Sourcing Finans

Hesap durumunu saklamak yerine olay dizisinden (event'lerden) yeniden hesaplayan finansal işlem takip sistemi.
Ayrıntılar için [docs/BRIEF.md](docs/BRIEF.md).

## Docker ile çalıştırma

```powershell
docker compose up --build
```

Swagger UI: <http://localhost:8000/docs>

Şema (`events`, `snapshots` tabloları) uygulama açılışında otomatik oluşturulur.
Veritabanını sıfırlamak için: `docker compose down -v`.
PostgreSQL host makinede `5434` portundan açılır (`POSTGRES_PORT` ile değiştirilebilir).

## Yerel geliştirme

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

Uygulamayı yerelde çalıştırma:

```powershell
# DATABASE_URL tanımlıysa PostgreSQL, değilse bellek içi event store kullanılır
uvicorn app.api.main:app --reload
```

## API

| Metot | Yol | Açıklama |
|---|---|---|
| POST | `/accounts` | Hesap aç (`owner`, `currency`) |
| POST | `/accounts/{id}/deposit` | Para yatır (`amount`, `description`) |
| POST | `/accounts/{id}/withdraw` | Para çek |
| GET | `/accounts/{id}/balance?as_of=...` | Bakiye (isteğe bağlı olarak geçmiş bir andaki) |
| GET | `/accounts/{id}/events` | Olay geçmişi |

Hata kodları: 404 hesap yok, 422 geçersiz tutar, 409 versiyon çakışması veya hesap zaten var, 400 yetersiz bakiye.

## Mimari

```
app/
  domain/          Saf Python: event'ler, Account aggregate'i, hatalar
  application/     Komutlar, handler'lar, EventStore/SnapshotStore Protocol'leri
  infrastructure/  PostgreSQL event/snapshot store, bellek içi store, mapper, şema
  api/             FastAPI route'ları ve şemaları
```

- Event store append-only: yalnızca INSERT yapılır.
- Optimistic concurrency: `UNIQUE (aggregate_id, version)` ihlali `409 Conflict` döner.
- Tutarlar `Decimal`; JSON'da string olarak taşınır.
- Her 50 event'te bir snapshot alınır; yükleme snapshot + sonraki event'lerle yapılır.
