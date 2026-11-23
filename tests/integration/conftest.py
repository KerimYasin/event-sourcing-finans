import pytest

from app.infrastructure.db import get_database_url, init_schema
from app.infrastructure.event_store import PostgresEventStore


@pytest.fixture(scope="session")
def database_url() -> str:
    url = get_database_url()
    if not url:
        pytest.skip("DATABASE_URL tanımlı değil")
    init_schema(url)
    return url


@pytest.fixture
def pg_store(database_url: str) -> PostgresEventStore:
    return PostgresEventStore(database_url)
