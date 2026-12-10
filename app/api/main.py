"""FastAPI uygulaması: bağımlılık kurulumu ve domain hatalarının HTTP'ye çevrilmesi."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, status
from fastapi.responses import FileResponse, JSONResponse

from app.api.routes import market_router, router
from app.domain.errors import (
    AccountAlreadyExists,
    AccountNotFound,
    ConcurrencyError,
    DomainError,
    InsufficientFunds,
    InvalidAmount,
    InvalidFillQuantity,
    InvalidOrderPrice,
    InvalidOrderSide,
    OrderNotActive,
    OrderNotFound,
    PriceUnavailable,
    UnsupportedAsset,
    UnsupportedPair,
)
from app.infrastructure.db import get_database_url, init_schema
from app.infrastructure.event_store import PostgresEventStore
from app.infrastructure.in_memory import InMemoryEventStore, InMemorySnapshotStore
from app.infrastructure.price_feed import create_default_price_feed
from app.infrastructure.snapshot_store import PostgresSnapshotStore

INDEX_HTML = Path(__file__).with_name("static") / "index.html"

ERROR_STATUS: dict[type[DomainError], int] = {
    AccountNotFound: status.HTTP_404_NOT_FOUND,
    OrderNotFound: status.HTTP_404_NOT_FOUND,
    InvalidAmount: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnsupportedAsset: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnsupportedPair: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidOrderSide: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidOrderPrice: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidFillQuantity: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InsufficientFunds: status.HTTP_400_BAD_REQUEST,
    AccountAlreadyExists: status.HTTP_409_CONFLICT,
    OrderNotActive: status.HTTP_409_CONFLICT,
    ConcurrencyError: status.HTTP_409_CONFLICT,
    PriceUnavailable: status.HTTP_503_SERVICE_UNAVAILABLE,
}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """DATABASE_URL varsa PostgreSQL, yoksa bellek içi store ve dayanıklı fiyat servisini kurar."""
    database_url = get_database_url()
    if database_url:
        init_schema(database_url)
        app.state.event_store = PostgresEventStore(database_url)
        app.state.snapshot_store = PostgresSnapshotStore(database_url)
    else:
        app.state.event_store = InMemoryEventStore()
        app.state.snapshot_store = InMemorySnapshotStore()
    app.state.price_feed = create_default_price_feed()
    yield


async def domain_error_handler(request: Request, exc: Exception) -> JSONResponse:
    code = ERROR_STATUS.get(type(exc), status.HTTP_400_BAD_REQUEST)
    return JSONResponse(status_code=code, content={"error": type(exc).__name__, "detail": str(exc)})


def create_app() -> FastAPI:
    app = FastAPI(title="Event Sourcing Finans & Coin Borsası", version="2.0.0", lifespan=lifespan)
    app.include_router(market_router)
    app.include_router(router)
    app.add_exception_handler(DomainError, domain_error_handler)

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(INDEX_HTML)

    return app


app = create_app()
