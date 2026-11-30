from am_broker.app import create_app
from fastapi.testclient import TestClient


def test_healthz() -> None:
    client = TestClient(create_app())
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_internal_app_healthz() -> None:
    from am_broker.app import create_internal_app

    assert TestClient(create_internal_app()).get("/healthz").json() == {"status": "ok"}
