# Coin & Borsa Entegrasyonu Uygulama Planı (`COIN_INTEGRATION_PLAN.md`)

> **Durum:** Taslak / Onay Bekliyor (Henüz hiçbir kod dosyası değiştirilmedi)  
> **Mimari İlke:** Mevcut 4 katmanlı Event Sourcing mimarisi (`api -> application -> domain`, `infrastructure -> domain`), append-only PostgreSQL Event Store ve `Decimal` hassasiyeti %100 korunur.

---

## 1. Amaç ve Mevcut Mimarinin Korunması

Mevcut sistem tek para birimli basit bir hesap (`Account`: tek `balance: Decimal`, 3 event: `AccountOpened`, `MoneyDeposited`, `MoneyWithdrawn`) üzerinde çalışmaktadır. Bu plan, mevcut Event Sourcing çekirdeğini bozmadan sistemi **Binance / BtcTurk benzeri çoklu varlık (multi-asset) ve emir defteri (limit/market order) destekli bir finansal işlem takip sistemine** dönüştürmeyi hedefler.

### Korunan Temel İlkeler
- **Sıfır Doğrudan Bakiye Güncellemesi:** `TRY`, `USDT`, `BTC`, `ETH` bakiyeleri (hem `available` hem `locked`) asla DB'de `UPDATE`/`DELETE` edilmez; yalnızca append-only `events` tablosundan replay edilerek hesaplanır.
- **Sıfır `float` / `double`:** Domain, application, infrastructure (harici API yanıtları dahil) ve API/UI katmanlarının hiçbirinde `float` kullanılmaz; tüm finansal değerler `Decimal` (DB/JSON'da string) olarak taşınır.
- **Geriye Dönük Uyumluluk:** Mevcut `events` tablosu şeması (`id`, `event_id`, `aggregate_id`, `version`, `event_type`, `payload JSONB`, `occurred_at`) değişmeden kalır. Eski `AccountOpened`, `MoneyDeposited`, `MoneyWithdrawn` olayları yeni çoklu varlık `Account` aggregate'inde sorunsuz replay edilir.
- **Mevcut Bağımlılıklar Yeterli:** Harici HTTP çağrıları için `requirements.txt` içinde zaten bulunan `httpx==0.28.1` kullanılır; yeni harici kütüphane eklenmez.

```mermaid
flowchart LR
    API["API Katmanı<br/>FastAPI + Web UI"] --> APP["Application Katmanı<br/>Commands / Handlers / Ports"]
    APP --> DOM["Domain Katmanı (Saf Python)<br/>Account Aggregate · AssetBalance · Order · Events"]
    INF_ES["Infrastructure: Event & Snapshot Store<br/>PostgreSQL (JSONB) / InMemory"] -.->|implements EventStore| APP
    INF_PF["Infrastructure: PriceFeed<br/>Binance -> BtcTurk -> Cache -> Fallback"] -.->|implements PriceFeed| APP
    INF_ES --> DOM
    INF_PF --> DOM
```

---

## 2. Çoklu Varlık (`TRY`, `USDT`, `BTC`, `ETH`) ve `Available / Locked` Bakiye Dönüşümü

### 2.1. Domain Değer Nesneleri

`app/domain/models.py` (yeni, saf Python) içinde sabit varlık tanımları, parite kuralları ve bakiye/emir modelleri tanımlanır:

```python
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from enum import StrEnum
from uuid import UUID

class Asset(StrEnum):
    TRY = "TRY"
    USDT = "USDT"
    BTC = "BTC"
    ETH = "ETH"

# Varlık bazlı ondalık hassasiyet (en küçük birim)
ASSET_QUANTUM: dict[Asset, Decimal] = {
    Asset.TRY:  Decimal("0.01"),        # 2 ondalık (kuruş)
    Asset.USDT: Decimal("0.0001"),      # 4 ondalık
    Asset.BTC:  Decimal("0.00000001"),  # 8 ondalık (satoshi)
    Asset.ETH:  Decimal("0.00000001"),  # 8 ondalık
}

class OrderSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"

class OrderStatus(StrEnum):
    OPEN = "OPEN"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"

SUPPORTED_PAIRS: dict[str, tuple[Asset, Asset]] = {
    "BTC/TRY":  (Asset.BTC, Asset.TRY),
    "ETH/TRY":  (Asset.ETH, Asset.TRY),
    "USDT/TRY": (Asset.USDT, Asset.TRY),
    "BTC/USDT": (Asset.BTC, Asset.USDT),
    "ETH/USDT": (Asset.ETH, Asset.USDT),
}

@dataclass(frozen=True)
class AssetBalance:
    available: Decimal = Decimal("0")
    locked: Decimal = Decimal("0")

    @property
    def total(self) -> Decimal:
        return self.available + self.locked

@dataclass(frozen=True)
class LimitOrder:
    order_id: UUID
    pair: str
    side: OrderSide
    price: Decimal            # Limit birim fiyat (quote cinsinden)
    quantity: Decimal         # Toplam emir miktarı (base cinsinden)
    filled_quantity: Decimal  # Şimdiye kadar eşleşen miktar (base cinsinden)
    locked_asset: Asset       # Kilitlenen varlık (BUY -> quote, SELL -> base)
    locked_remaining: Decimal # Hâlâ kilitli tutar
    status: OrderStatus

    @property
    def remaining_quantity(self) -> Decimal:
        return self.quantity - self.filled_quantity
```

### 2.2. `Account` Aggregate Dönüşümü

Mevcut `self.balance: Decimal` alanı kaldırılır; bunun yerine tüm desteklenen varlıklar için `self.balances: dict[Asset, AssetBalance]` ve açık/geçmiş emirler için `self.orders: dict[UUID, LimitOrder]` tutulur:

- Hesap açıldığında (`AccountOpened`) 4 varlık da sıfır `AssetBalance(available=0, locked=0)` ile başlatılır.
- **Geriye dönük uyumluluk property'si:** Mevcut `account.balance` erişimleri (eski testler ve `/balance` yanıtındaki geriye dönük uyumlu alan için) hesabın ana para biriminin (`self.currency`, varsayılan `TRY`) `available` bakiyesini döndürebilir.
- **Bakiye Değişmezleri (Invariants):** Her `apply()` adımında hiçbir varlığın `available` veya `locked` değeri `< 0` olamaz; komut metotları (`deposit_fiat`, `execute_market_order`, `place_limit_order`, `fill_order`, `cancel_order`) event üretmeden önce bakiye, miktar, fiyat, parite ve emir durumu kurallarını doğrular.

### 2.3. Kullanılabilir / Kilitli (`Available` / `Locked`) Bakiye Akışı

| İşlem | `BUY` (Örn: `BTC/TRY`) | `SELL` (Örn: `BTC/TRY`) |
|---|---|---|
| **Fiat Yatırma (`FiatDeposited`)** | `TRY.available += amount` | — |
| **Piyasa Emri (`MarketOrderExecuted`)** | `TRY.available -= quote_total`<br>`BTC.available += base_qty` | `BTC.available -= base_qty`<br>`TRY.available += quote_total` |
| **Limit Emri Açma (`LimitOrderPlaced`)** | `lock = qty * limit_price`<br>`TRY.available -= lock`<br>`TRY.locked += lock` | `lock = qty`<br>`BTC.available -= lock`<br>`BTC.locked += lock` |
| **Emir Eşleşme (`OrderFilled`)** | `release = fill_qty * limit_price`<br>`spent = fill_qty * exec_price`<br>`TRY.locked -= release`<br>`TRY.available += (release - spent)` *(fiyat iyileşmesi iadesi)*<br>`BTC.available += fill_qty` | `BTC.locked -= fill_qty`<br>`TRY.available += fill_qty * exec_price` |
| **Emir İptali (`OrderCancelled`)** | `TRY.locked -= remaining_locked`<br>`TRY.available += remaining_locked` | `BTC.locked -= remaining_locked`<br>`BTC.available += remaining_locked` |
| **Komisyon Kesintisi (`FeeCharged`)** | `fee_asset.available -= fee_amount` *(varsayılan: alınan varlıktan, `BTC`)* | `fee_asset.available -= fee_amount` *(varsayılan: alınan varlıktan, `TRY`)* |

> **Komisyon Tasarım Notu (Binance/BtcTurk Standardı):** Komisyonun varsayılan oran olarak `%0.1` (`Decimal("0.001")`) ile **alınan varlıktan** kesilmesi (`BUY` işleminde `BTC`'den, `SELL` işleminde `TRY`'den) hem gerçek borsa standardıyla örtüşür hem de limit emrinde kilitlenen tutarın üstüne ayrıca komisyon rezervi tutma karmaşıklığını ve negatif bakiye riskini ortadan kaldırır. Her işlemde komisyon ayrı bir `FeeCharged` eventi olarak atomik biçimde kaydedilir.

---

## 3. Yeni Event Tipleri ve Veri Şemaları

Tüm event'ler `app/domain/events.py` içinde `@dataclass(frozen=True)` olarak tanımlanır ve `app/infrastructure/mapper.py` üzerinden JSONB'ye **tüm `Decimal`, `UUID`, `Enum` değerleri string** olacak şekilde serileştirilir.

### 3.1. Korunan Mevcut Event'ler (Geriye Dönük Uyumluluk)
1. `AccountOpened(account_id: UUID, owner: str, currency: str)`
2. `MoneyDeposited(account_id: UUID, amount: Decimal, description: str = "")` *(hesabın `currency` varlığına ekler)*
3. `MoneyWithdrawn(account_id: UUID, amount: Decimal, description: str = "")` *(hesabın `currency` varlığından düşer)*

### 3.2. Yeni Borsa Event'leri ve JSONB Şemaları

#### 1) `FiatDeposited`
Hesaba itibari para (veya cüzdan varlığı: `TRY`, `USDT`, `BTC`, `ETH`) yatırma olayı.
```python
@dataclass(frozen=True)
class FiatDeposited:
    account_id: UUID
    asset: str           # Örn: "TRY" (veya "USDT")
    amount: Decimal      # > 0, varlık hassasiyetinde
    reference: str = ""  # Havale/EFT açıklaması veya referans kodu
```
JSONB `payload` örneği:
```json
{
  "account_id": "7f3c...",
  "asset": "TRY",
  "amount": "100000.00",
  "reference": "FAST Havale"
}
```

#### 2) `MarketOrderExecuted`
Piyasa fiyatından anında gerçekleşen alım veya satım olayı. Komut tek çağrıda `[MarketOrderExecuted, FeeCharged]` olay çiftini üretir ve tek `store.append()` ile atomik olarak yazar.
```python
@dataclass(frozen=True)
class MarketOrderExecuted:
    account_id: UUID
    order_id: UUID
    pair: str            # "BTC/TRY", "ETH/TRY", "USDT/TRY" ...
    side: str            # "BUY" | "SELL"
    quantity: Decimal    # Base varlık miktarı (örn. 0.01000000 BTC)
    price: Decimal       # Birim gerçekleşme fiyatı (quote cinsinden)
    total: Decimal       # quantity * price (quote cinsinden, quantized)
    price_source: str    # "binance" | "btcturk" | "cache" | "fallback"
```
JSONB `payload` örneği:
```json
{
  "account_id": "7f3c...",
  "order_id": "a12b...",
  "pair": "BTC/TRY",
  "side": "BUY",
  "quantity": "0.01000000",
  "price": "2443887.00",
  "total": "24438.87",
  "price_source": "binance"
}
```

#### 3) `LimitOrderPlaced`
Belirli bir limit fiyatla emir açma ve ilgili bakiyeyi `available` → `locked` aktarma olayı.
```python
@dataclass(frozen=True)
class LimitOrderPlaced:
    account_id: UUID
    order_id: UUID
    pair: str            # "BTC/TRY"
    side: str            # "BUY" | "SELL"
    quantity: Decimal    # Base miktar
    limit_price: Decimal # Hedef birim fiyat (quote cinsinden)
    locked_asset: str    # BUY -> quote ("TRY"), SELL -> base ("BTC")
    locked_amount: Decimal
```

#### 4) `OrderFilled`
Açık bir limit emrinin **kısmi veya tam** eşleşme olayı. Kısmi dolum desteklenir; aynı `order_id` için birden fazla `OrderFilled` olayı oluşabilir. Eşleşme komisyonu ayrı `FeeCharged` eventi ile birlikte atomik olarak kaydedilir.
```python
@dataclass(frozen=True)
class OrderFilled:
    account_id: UUID
    order_id: UUID
    pair: str
    side: str
    fill_quantity: Decimal     # Bu eşleşmede dolan base miktar
    execution_price: Decimal   # Gerçekleşen fiyat (BUY <= limit_price, SELL >= limit_price)
    fill_total: Decimal        # fill_quantity * execution_price
    released_locked: Decimal   # Kilitten çözülen tutar (BUY: fill_qty * limit_price, SELL: fill_qty)
    remaining_quantity: Decimal
    is_fully_filled: bool
```

#### 5) `OrderCancelled`
Açık veya kısmi dolmuş bir limit emrinin iptali ve kalan kilitli bakiyenin `locked` → `available` serbest bırakılması.
```python
@dataclass(frozen=True)
class OrderCancelled:
    account_id: UUID
    order_id: UUID
    pair: str
    released_asset: str
    released_amount: Decimal
    reason: str = "USER_REQUESTED"
```

#### 6) `FeeCharged`
Her piyasa emri veya limit emri eşleşmesi için komisyon kesintisini açık ve denetlenebilir biçimde kaydeden bağımsız olay.
```python
@dataclass(frozen=True)
class FeeCharged:
    account_id: UUID
    order_id: UUID
    asset: str           # Komisyonun kesildiği varlık
    amount: Decimal      # Kesilen komisyon tutarı (Decimal)
    fee_rate: Decimal    # Uygulanan oran, örn. Decimal("0.001") (%0.1)
    reason: str          # "MARKET_ORDER" | "LIMIT_ORDER_FILL"
```

### 3.3. Snapshot Şema Güncellemesi (`snapshots.state` JSONB)
Mevcut `snapshots` tablosunun DDL'i değişmez (`aggregate_id`, `version`, `state JSONB`, `created_at`). `state` JSONB payload'ı çoklu varlık ve açık emirleri içerecek şekilde `schema_version: 2` formatına geçer:
```json
{
  "schema_version": 2,
  "owner": "Kerim",
  "currency": "TRY",
  "is_open": true,
  "balances": {
    "TRY":  {"available": "75561.13", "locked": "10000.00"},
    "USDT": {"available": "0", "locked": "0"},
    "BTC":  {"available": "0.00999000", "locked": "0"},
    "ETH":  {"available": "0", "locked": "0"}
  },
  "orders": {
    "b91e...": {
      "order_id": "b91e...",
      "pair": "BTC/TRY",
      "side": "BUY",
      "price": "2200000.00",
      "quantity": "0.00454545",
      "filled_quantity": "0",
      "locked_asset": "TRY",
      "locked_remaining": "10000.00",
      "status": "OPEN"
    }
  }
}
```
> Eski `schema_version` içermeyen (v1) bir snapshot DB'de mevcutsa `PostgresSnapshotStore.load_latest()` bunu yok sayıp `None` döner ve sistem otomatik olarak `events` tablosundan güvenli tam replay yapar.

---

## 4. Public API Fiyat Servisi, Fallback ve Cache Mekanizması

### 4.1. Canlı API Doğrulama Bulguları (Tarayıcı ile Doğrulandı)

| Sağlayıcı | Endpoint (API Key Gerektirmez) | Durum (Bu Ağda) | Sembol Formatı | Fiyat Veri Tipi |
|---|---|---|---|---|
| **Binance (Birincil)** | `GET https://api.binance.com/api/v3/ticker/price?symbols=["BTCTRY","ETHTRY","USDTTRY"]` | **HTTP 200 OK — Canlı Çalışıyor** | `BTCTRY`, `ETHTRY`, `USDTTRY` | **JSON String** (`"2443887.00000000"`) → doğrudan `Decimal(...)` |
| **BtcTurk (İkincil)** | `GET https://api.btcturk.com/api/v2/ticker` (veya `?pairSymbol=BTCTRY`) | `ERR_CONNECTION_RESET` (bu ağda sıfırlanıyor; farklı ağda erişilebilir) | `pair`: `BTCTRY` / `pairNormalized`: `BTC_TRY` | **JSON Number** → `json.loads(..., parse_float=Decimal, parse_int=Decimal)` ile **float'a hiç çevrilmeden** `Decimal` |

> **Kritik Mühendislik Bulgusu:** Bu ağda `api.btcturk.com` bağlantısı resetlenirken `api.binance.com` tek istekte 3 pariteyi de hızlı ve auth'suz döndürüyor. Bu nedenle **Binance birincil kaynak**, **BtcTurk ikincil HTTP kaynak**, ardından **TTL/Stale Cache** ve son çare olarak **yapılandırılabilir Statik Fallback** sırası en dayanıklı mimariyi sağlar.

### 4.2. Port & Adaptör Tasarımı

- **`app/application/ports.py`** içine `PriceQuote` ve `PriceFeed(Protocol)` eklenir:
  ```python
  @dataclass(frozen=True)
  class PriceQuote:
      pair: str          # "BTC/TRY"
      price: Decimal     # Kesinlikle Decimal
      source: str        # "binance" | "btcturk" | "cache" | "stale_cache" | "fallback"
      fetched_at: datetime
      is_stale: bool = False

  class PriceFeed(Protocol):
      def get_price(self, pair: str) -> PriceQuote: ...
      def get_prices(self, pairs: Sequence[str] | None = None) -> dict[str, PriceQuote]: ...
  ```
- **`app/infrastructure/price_feed.py`** içinde `ResilientPriceFeed` implementasyonu:
  1. **Taze Cache Kontrolü (TTL = 15 sn, env: `PRICE_CACHE_TTL_SECONDS`):** Cache'de TTL süresi dolmamış fiyat varsa ağa çıkmadan döner (`source="cache"`).
  2. **Birincil Sağlayıcı — Binance (`httpx`, timeout = 3 sn):** Tek toplu istekle (`symbols=["BTCTRY","ETHTRY","USDTTRY","BTCUSDT","ETHUSDT"]`) tüm pariteleri çeker, `Decimal(item["price"])` ile parse eder, cache'i günceller (`source="binance"`).
  3. **İkincil Sağlayıcı — BtcTurk (`httpx`, timeout = 3 sn):** Binance erişilemez veya hata verirse `api.btcturk.com/api/v2/ticker` çağrılır. Yanıt `json.loads(resp.text, parse_float=Decimal, parse_int=Decimal)` ile parse edilir (asla `resp.json()` ile float üretilmez!), `last` değeri alınır (`source="btcturk"`).
  4. **Bayat Cache Fallback (`stale_cache`):** Her iki API de erişilemezse ve daha önce başarıyla alınmış bir fiyat cache'de duruyorsa o fiyat `is_stale=True`, `source="stale_cache"` olarak döner.
  5. **Son Çare Statik Fallback (`fallback`):** Uygulama yeni açıldıysa ve hiç canlı fiyat alınamadıysa, ortam değişkeninden (`FALLBACK_PRICES_JSON`) veya varsayılan güncel referans `Decimal` tablosundan (`BTC/TRY`, `ETH/TRY`, `USDT/TRY`) döner (`is_stale=True`, `source="fallback"`). Böylece sunum/demo sırasında internet kopsa dahi sistem asla çökmez.
  6. **Çapraz Parite Türetimi (Gerekirse):** Örneğin `BTC/USDT` istenirse doğrudan çekilebilir veya `BTC/TRY / USDT/TRY` üzerinden `Decimal` bölme ile türetilebilir.
  7. **Testler için `StaticPriceFeed`:** Birim ve API testlerinde ağ çağrısı yapmadan deterministik `Decimal` fiyatlarla test koşulabilir.

```mermaid
flowchart TD
    REQ["get_price(pair)"] --> TTL{"TTL Cache Taze mi?<br/>(<= 15 sn)"}
    TTL -->|Evet| RET_CACHE["Dön: cache (is_stale=False)"]
    TTL -->|Hayır| BIN["1. Binance Public API<br/>(timeout=3s, Decimal string)"]
    BIN -->|Başarılı| SAVE1["Cache Güncelle -> Dön: binance"]
    BIN -->|Hata / Timeout| BTC["2. BtcTurk Public API<br/>(timeout=3s, parse_float=Decimal)"]
    BTC -->|Başarılı| SAVE2["Cache Güncelle -> Dön: btcturk"]
    BTC -->|Hata / Reset| STALE{"3. Eski Cache Var mı?"}
    STALE -->|Evet| RET_STALE["Dön: stale_cache (is_stale=True)"]
    STALE -->|Hayır| FALLBACK["4. Statik Fallback Fiyatı<br/>Dön: fallback (is_stale=True)"]
```

---

## 5. Time-Travel / Replay Tasarımı (Tarih ve Event Sırası Bazlı)

Mevcut sistemde yalnızca `as_of: datetime` parametresiyle tekil bakiye sorgulanabilmektedir. Yeni tasarımda **hem belirli bir tarihe (`as_of`) hem de belirli bir event sırasına/versiyona (`up_to_version`)** kadar tüm olayların baştan oynatılıp **o andaki tüm coin bakiyelerinin (`TRY`, `USDT`, `BTC`, `ETH` — `available`, `locked`, `total`) ve açık limit emirlerinin** hesaplanması sağlanır.

### 5.1. EventStore ve Handler Değişiklikleri

1. **`EventStore.load()` imzası genişletilir:**
   ```python
   def load(
       self,
       aggregate_id: UUID,
       as_of: datetime | None = None,
       after_version: int = 0,
       up_to_version: int | None = None,
   ) -> list[StoredEvent]: ...
   ```
   - **PostgreSQL SQL sorgusu:**
     ```sql
     SELECT event_id, version, event_type, payload, occurred_at
     FROM events
     WHERE aggregate_id = %s
       AND version > %s
       AND (%s::int IS NULL OR version <= %s::int)
       AND (%s::timestamptz IS NULL OR occurred_at <= %s::timestamptz)
     ORDER BY version
     ```
   - **InMemoryEventStore:** `s.version > after_version and (up_to_version is None or s.version <= up_to_version) and (as_of is None or s.occurred_at <= as_of)`.

2. **`AccountHandlers._load()` Time-Travel Kuralı:**
   - `as_of is not None` **veya** `up_to_version is not None` ise **snapshot her zaman atlanır** ve versiyon 0'dan hedef noktaya kadar tam replay yapılır (`Account.from_history(...)`).
   - Normal (güncel) okumalarda mevcut snapshot + sonraki event'ler optimizasyonu aynen korunur.

3. **Adım Adım Replay Servisi (`handlers.replay_timeline(account_id, as_of=..., up_to_version=...)`):**
   - Olayları sırayla `Account.apply(event)` üzerinden geçirir ve her event versiyonu sonrasında hesaplanan `balances` (4 varlık × `available`/`locked`/`total`) görüntüsünü bir liste halinde döndürür.
   - Bu sayede hem sunumda **her olayın tüm coin bakiyelerini nasıl değiştirdiği** tek tek gösterilebilir hem de frontend (`index.html`) tarafında hiçbir JS float hesabı yapılmadan backend'in saf `Decimal` sonuçları gösterilir.

### 5.2. Yeni & Güncellenen API Uç Noktaları

| Metot | Yol | Açıklama |
|---|---|---|
| `GET` | `/market/prices` | `BTC/TRY`, `ETH/TRY`, `USDT/TRY` (+ `BTC/USDT`, `ETH/USDT`) anlık fiyatları, kaynak (`binance`/`btcturk`/`cache`/`fallback`) ve zaman damgası |
| `POST` | `/accounts` | Hesap aç (mevcut; çoklu varlık cüzdanı başlatır) |
| `GET` | `/accounts` | *(Opsiyonel kolaylık)* Event store'daki `AccountOpened` olaylarından mevcut hesap listesini döner (UI `localStorage` bağımlılığını ortadan kaldırır) |
| `POST` | `/accounts/{id}/deposit` | Mevcut yatırma uç noktası (geriye dönük uyumlu) |
| `POST` | `/accounts/{id}/withdraw` | Mevcut çekme uç noktası (geriye dönük uyumlu) |
| `POST` | `/accounts/{id}/fiat/deposit` | `FiatDeposited` olayı ekler (`asset`, `amount`, `reference`) |
| `POST` | `/accounts/{id}/orders/market` | Piyasa emri (`pair`, `side`, `quantity`) → `[MarketOrderExecuted, FeeCharged]` |
| `POST` | `/accounts/{id}/orders/limit` | Limit emri (`pair`, `side`, `quantity`, `limit_price`) → `[LimitOrderPlaced]` (bakiye kilitler) |
| `GET` | `/accounts/{id}/orders` | Replay ile hesaplanmış tüm açık / kısmi / dolmuş / iptal emirler (`?status=OPEN` filtreli) |
| `POST` | `/accounts/{id}/orders/{order_id}/fill` | Limit emrini kısmi veya tam eşleştir (`fill_quantity`, `execution_price` opsiyonel — verilmezse anlık piyasa fiyatı) → `[OrderFilled, FeeCharged]` |
| `POST` | `/accounts/{id}/orders/match` | Güncel piyasa fiyatına göre koşulu sağlayan tüm açık limit emirlerini otomatik eşleştirir |
| `POST` | `/accounts/{id}/orders/{order_id}/cancel` | Açık/kısmi limit emrini iptal eder ve kalan kilitli bakiyeyi serbest bırakır → `[OrderCancelled]` |
| `GET` | `/accounts/{id}/balance?as_of=...&up_to_version=...` | Güncel veya belirli tarih/versiyondaki tüm varlık bakiyeleri (`balances: {TRY, USDT, BTC, ETH}` her biri `available`, `locked`, `total`) + geriye dönük uyumlu `balance` alanı + açık emir özeti |
| `GET` | `/accounts/{id}/replay?as_of=...&up_to_version=...` | 1'den hedef noktaya kadar olay olay bakiye değişim zaman çizelgesi (saf `Decimal` string) |
| `GET` | `/accounts/{id}/events` | Tüm olay geçmişi (mevcut; yeni event tiplerini de döndürür) |

---

## 6. Değişecek ve Yeni Eklenecek Dosyalar Listesi

### Domain Katmanı (Saf Python — Framework/DB Bağımlılığı Yok)
- **[NEW]** `app/domain/models.py` — `Asset`, `ASSET_QUANTUM`, `OrderSide`, `OrderStatus`, `SUPPORTED_PAIRS`, `AssetBalance`, `LimitOrder`, `quantize_asset()` yardımcı fonksiyonu.
- **[MODIFY]** `app/domain/events.py` — Yeni immutable event dataclass'ları (`FiatDeposited`, `MarketOrderExecuted`, `LimitOrderPlaced`, `OrderFilled`, `OrderCancelled`, `FeeCharged`) ve genişletilmiş `DomainEvent` union tipi.
- **[MODIFY]** `app/domain/errors.py` — Borsa domain hataları: `UnsupportedAsset`, `UnsupportedPair`, `OrderNotFound`, `OrderNotActive`, `InvalidOrderPrice`, `InvalidFillQuantity`, `PriceUnavailable`.
- **[MODIFY]** `app/domain/account.py` — Çoklu varlık `balances: dict[Asset, AssetBalance]` ve `orders: dict[UUID, LimitOrder]` durumu; yeni komut metotları (`deposit_fiat`, `execute_market_order`, `place_limit_order`, `fill_order`, `cancel_order`); yeni event'ler için `apply()` dalları; geriye dönük uyumlu `balance` property'si; v2 `AccountSnapshot`.

### Application Katmanı
- **[MODIFY]** `app/application/commands.py` — `DepositFiat`, `ExecuteMarketOrder`, `PlaceLimitOrder`, `FillOrder`, `CancelOrder`, `MatchOpenOrders` komut dataclass'ları.
- **[MODIFY]** `app/application/ports.py` — `EventStore.load()` metoduna `up_to_version: int | None = None` eklenmesi; `EventStore.list_account_ids()` (hesap listeleme için); `PriceQuote` ve `PriceFeed(Protocol)` tanımları.
- **[MODIFY]** `app/application/handlers.py` — Yeni borsa komut handler'ları, komisyon hesaplama politikası (`DEFAULT_FEE_RATE = Decimal("0.001")`), `get_account(account_id, as_of=..., up_to_version=...)`, `replay_timeline(...)` ve `match_open_orders(...)`.

### Infrastructure Katmanı
- **[NEW]** `app/infrastructure/price_feed.py` — `ResilientPriceFeed` (Binance primary → BtcTurk secondary `parse_float=Decimal` → TTL/stale cache → statik fallback) ve testler için `StaticPriceFeed`.
- **[MODIFY]** `app/infrastructure/mapper.py` — 6 yeni event tipinin `EVENT_TYPES` sözlüğüne eklenmesi ve `bool` / `Decimal` / `UUID` güvenli serileştirme/deserileştirme.
- **[MODIFY]** `app/infrastructure/event_store.py` — `_SELECT` sorgusuna `up_to_version` filtresi eklenmesi; `list_account_ids()` metodu.
- **[MODIFY]** `app/infrastructure/in_memory.py` — `load(..., up_to_version=...)` ve `list_account_ids()` desteği.
- **[MODIFY]** `app/infrastructure/snapshot_store.py` — v2 çoklu varlık + açık emir JSONB snapshot serileştirme/deserileştirme (v1 snapshot görülürse güvenle `None` dönüp tam replay tetikler).

### API ve Web Arayüzü Katmanı
- **[MODIFY]** `app/api/schemas.py` — Çoklu varlık bakiye (`AssetBalanceResponse`, `WalletBalanceResponse`), piyasa/limit emir request/response şemaları, fiyat şeması (`PriceQuoteResponse`), replay adımı şeması (`ReplayStepResponse`).
- **[MODIFY]** `app/api/routes.py` — Yeni `/market/prices`, `/accounts/{id}/fiat/deposit`, `/accounts/{id}/orders/*`, `/accounts/{id}/replay` uç noktaları ve `/balance` uç noktasına `up_to_version` parametresi eklenmesi.
- **[MODIFY]** `app/api/main.py` — Lifespan içinde `ResilientPriceFeed` kurulumu ve yeni domain hatalarının HTTP durum kodlarına (400 / 404 / 422 / 503) eşlenmesi.
- **[MODIFY]** `app/api/static/index.html` — Borsa tarzı güncel arayüz: canlı `BTC/TRY`, `ETH/TRY`, `USDT/TRY` fiyat bandı (kaynak rozetiyle), 4 varlık için `Available / Locked / Total` bakiye kartları, Fiat Yatırma + Market/Limit Emir + Emir Defteri (Kısmi Dolum / Eşleştir / İptal) paneli, **Versiyon (#) ve Tarih bazlı Time-Travel Slider/Seçici** ve JS `parseFloat`/`toCents` kullanımının tamamen kaldırılması.

### Test ve Dokümantasyon
- **[NEW]** `tests/test_trading_domain.py` — Çoklu varlık `available`/`locked` geçişleri, piyasa emri, limit emri (kısmi dolum, fiyat iyileşmesi iadesi, iptal), `FeeCharged` doğrulaması ve `float` reddi testleri.
- **[NEW]** `tests/test_price_feed.py` — Binance başarı, Binance hata → BtcTurk fallback (ve `parse_float=Decimal` doğrulaması), TTL cache, stale cache ve statik fallback birim testleri (mock HTTP transport ile).
- **[NEW]** `tests/test_trading_api.py` — Uçtan uca borsa akışı API testleri (fiat yatırma → piyasa alım → limit emir → kısmi eşleşme → iptal → `up_to_version` & `as_of` time-travel → `/replay`).
- **[MODIFY]** `tests/test_event_store.py`, `tests/test_snapshot.py`, `tests/test_time_travel.py`, `tests/integration/test_concurrency.py` — Yeni event'ler, v2 snapshot round-trip ve `up_to_version` PostgreSQL/InMemory testleri.
- **[MODIFY]** `README.md` ve `.env.example` — Yeni API uç noktaları ve `PRICE_CACHE_TTL_SECONDS`, `FALLBACK_PRICES_JSON` yapılandırma değişkenlerinin belgelenmesi.

---

## 7. Doğrulama Planı

1. **Birim ve API Testleri (PostgreSQL gerektirmez):**
   ```powershell
   .venv\Scripts\pytest.exe -v
   ```
   - Mevcut tüm testlerin geriye dönük uyumlu biçimde geçmesi.
   - Yeni domain, price feed fallback/cache, replay/time-travel (`up_to_version` & `as_of`) ve API testlerinin tamamının geçmesi.
   - `Decimal` hassasiyet testleri: `0.00000001 BTC` gibi satoshi düzeyindeki işlemlerde hiçbir kayıp olmaması ve `float` girişlerinin reddedilmesi.
2. **PostgreSQL Entegrasyon Testleri (Docker Compose):**
   ```powershell
   docker compose up -d db
   $env:DATABASE_URL = "postgresql://finance:finance@localhost:5434/finance"
   .venv\Scripts\pytest.exe -v
   ```
3. **Canlı Demo & Arayüz Doğrulaması:**
   - `uvicorn app.api.main:app --reload` ile uygulamanın başlatılması.
   - `/market/prices` üzerinden canlı Binance fiyatının gelmesi; ağ kapalı/simüle hata durumunda cache ve fallback mekanizmasının çalışması.
   - Web arayüzü (`/`) ve Swagger UI (`/docs`) üzerinden: Hesap aç → `100.000 TRY` yatır → `BTC/TRY` piyasa alımı yap → `ETH/TRY` limit emri ver (kilitli `TRY` bakiyesini gör) → kısmi eşleştir → kalanı iptal et → Event #2, #3, #5'e **Time-Travel** yaparak tüm coin bakiyelerinin o anki değerlerini doğrula.
