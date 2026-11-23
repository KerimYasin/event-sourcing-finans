from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.api.routes import get_event_store
from app.infrastructure.in_memory import InMemoryEventStore


@pytest.fixture
def client() -> TestClient:
    app = create_app()
    store = InMemoryEventStore()
    app.dependency_overrides[get_event_store] = lambda: store
    return TestClient(app)


def open_account(client: TestClient) -> str:
    response = client.post("/accounts", json={"owner": "Kerim", "currency": "TRY"})
    assert response.status_code == 201
    return response.json()["account_id"]


def test_end_to_end_flow(client: TestClient) -> None:
    account_id = open_account(client)

    deposit = client.post(f"/accounts/{account_id}/deposit", json={"amount": "100.50", "description": "maaş"})
    assert deposit.status_code == 200
    assert deposit.json()["balance"] == "100.50"

    withdraw = client.post(f"/accounts/{account_id}/withdraw", json={"amount": "30.25"})
    assert withdraw.status_code == 200

    balance = client.get(f"/accounts/{account_id}/balance").json()
    assert balance["balance"] == "70.25"
    assert balance["currency"] == "TRY"
    assert balance["version"] == 3

    events = client.get(f"/accounts/{account_id}/events").json()
    assert [e["event_type"] for e in events] == ["AccountOpened", "MoneyDeposited", "MoneyWithdrawn"]
    assert [e["version"] for e in events] == [1, 2, 3]
    assert events[1]["data"]["amount"] == "100.50"
    assert events[1]["data"]["description"] == "maaş"


def test_unknown_account_returns_404(client: TestClient) -> None:
    unknown = uuid4()

    assert client.get(f"/accounts/{unknown}/balance").status_code == 404
    assert client.get(f"/accounts/{unknown}/events").status_code == 404
    assert client.post(f"/accounts/{unknown}/deposit", json={"amount": "1"}).status_code == 404


@pytest.mark.parametrize("amount", ["0", "-5", "1.234", "abc"])
def test_invalid_amount_returns_422(client: TestClient, amount: str) -> None:
    account_id = open_account(client)

    response = client.post(f"/accounts/{account_id}/deposit", json={"amount": amount})

    assert response.status_code == 422


def test_insufficient_funds_returns_400(client: TestClient) -> None:
    account_id = open_account(client)

    response = client.post(f"/accounts/{account_id}/withdraw", json={"amount": "10"})

    assert response.status_code == 400
    assert response.json()["error"] == "InsufficientFunds"


def test_root_serves_ui(client: TestClient) -> None:
    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "Event Sourcing Finans" in response.text


def test_invalid_currency_returns_422(client: TestClient) -> None:
    response = client.post("/accounts", json={"owner": "Kerim", "currency": "lira"})

    assert response.status_code == 422
