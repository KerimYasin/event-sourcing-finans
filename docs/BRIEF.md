# Brief

Bu dosya ödev tanımıdır. Proje adı, kısa açıklama, kapsam, event'ler, API uçları, veri saklama ve demo listesi [README](../README.md) başındadır. Dosya dosya açıklama [inceleme rehberi](INCELEME.md) içindedir.

## Amaç
Hesap durumunu olay dizisinden yeniden hesaplayan finansal işlem takip sistemi.

## MVP (zorunlu)
1. Hesap açma
2. Para yatırma / çekme
3. Event store'a kalıcı yazma (PostgreSQL)
4. Bakiyeyi olaylardan hesaplama
5. Hesabın olay geçmişini listeleme

## Bonus (MVP bitince)
- Belirli tarihteki bakiye (time travel): `GET /accounts/{id}/balance?as_of=...`
- Snapshot (her N olayda bir)
- Projection / read model tablosu
- Hesaplar arası transfer

## Olaylar
- AccountOpened(account_id, owner, currency)
- MoneyDeposited(account_id, amount, description)
- MoneyWithdrawn(account_id, amount, description)

## Event store şeması
```sql
CREATE TABLE events (
  id            BIGSERIAL PRIMARY KEY,
  event_id      UUID NOT NULL UNIQUE,
  aggregate_id  UUID NOT NULL,
  version       INT  NOT NULL,
  event_type    TEXT NOT NULL,
  payload       JSONB NOT NULL,
  occurred_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (aggregate_id, version)
);
```

## API
- POST /accounts
- POST /accounts/{id}/deposit
- POST /accounts/{id}/withdraw
- GET  /accounts/{id}/balance
- GET  /accounts/{id}/events

## Klasör yapısı
```
app/
  domain/          events.py, account.py, errors.py
  application/     commands.py, handlers.py, ports.py
  infrastructure/  db.py, event_store.py
  api/             main.py, routes.py, schemas.py
tests/
docs/
docker-compose.yml, Dockerfile, requirements.txt
.github/workflows/ci.yml
```

## Teslim
Çalışan MVP + doküman + 10–15 dk canlı demo (Swagger UI üzerinden), sunum 28.12.2026.
