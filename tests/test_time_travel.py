from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.api.routes import get_event_store
from app.infrastructure.in_memory import InMemoryEventStore

START = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def hourly_clock() -> Iterator[datetime]:
    """Her event için bir saat ilerleyen sahte saat: 09:00, 10:00, 11:00, ..."""
    current = START
    while True:
        yield current
        current += timedelta(hours=1)


@pytest.fixture
def client() -> TestClient:
    ticks = hourly_clock()
    store = InMemoryEventStore(clock=lambda: next(ticks))
    app = create_app()
    app.dependency_overrides[get_event_store] = lambda: store
    return TestClient(app)


@pytest.fixture
def account_id(client: TestClient) -> str:
    account_id = client.post("/accounts", json={"owner": "Kerim"}).json()["account_id"]  # 09:00
    client.post(f"/accounts/{account_id}/deposit", json={"amount": "100"})  # 10:00
    client.post(f"/accounts/{account_id}/withdraw", json={"amount": "30"})  # 11:00
    return account_id


@pytest.mark.parametrize(
    ("as_of", "balance", "version"),
    [
        ("2026-12-01T09:30:00Z", "0", 1),
        ("2026-12-01T10:00:00Z", "100", 2),
        ("2026-12-01T10:59:59+00:00", "100", 2),
        ("2026-12-01T14:00:00+03:00", "70", 3),
        ("2026-12-01T12:00:00", "70", 3),
    ],
)
def test_balance_as_of(client: TestClient, account_id: str, as_of: str, balance: str, version: int) -> None:
    response = client.get(f"/accounts/{account_id}/balance", params={"as_of": as_of})

    assert response.status_code == 200
    assert response.json()["balance"] == balance
    assert response.json()["version"] == version


def test_as_of_before_opening_returns_404(client: TestClient, account_id: str) -> None:
    response = client.get(f"/accounts/{account_id}/balance", params={"as_of": "2026-12-01T08:00:00Z"})

    assert response.status_code == 404


def test_without_as_of_returns_current_balance(client: TestClient, account_id: str) -> None:
    assert client.get(f"/accounts/{account_id}/balance").json()["balance"] == "70"


def test_invalid_as_of_returns_422(client: TestClient, account_id: str) -> None:
    assert client.get(f"/accounts/{account_id}/balance", params={"as_of": "dün"}).status_code == 422
