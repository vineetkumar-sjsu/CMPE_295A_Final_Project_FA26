"""P1-NG-00: every llm-gateway route from docs/plan/06 §2.1 is declared, guarded and returns 501."""

from uuid import uuid4

import pytest
from am_llm_gateway.app import create_app
from am_llm_gateway.settings import Settings
from fastapi.testclient import TestClient

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}

ROUTES = [
    (
        "POST",
        "/internal/v1/chat",
        {"profile": "fast", "messages": [{"role": "user", "content": "hi"}]},
    ),
    ("POST", "/internal/v1/embed", {"texts": ["hello"]}),
    ("GET", "/internal/v1/profiles", None),
    ("GET", "/internal/v1/budget", None),
    (
        "PUT",
        f"/internal/v1/mock-rules/runs/{uuid4()}",
        {"rules": [{"name": "r", "respond": {"text": "hi"}}]},
    ),
]


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(Settings(internal_token=TOKEN)))


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_route_returns_not_implemented(
    client: TestClient, method: str, path: str, body: dict[str, object] | None
) -> None:
    resp = client.request(method, path, json=body, headers=AUTH)
    assert resp.status_code == 501
    assert resp.json()["error"]["code"] == "NOT_IMPLEMENTED"


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_route_requires_internal_token(
    client: TestClient, method: str, path: str, body: dict[str, object] | None
) -> None:
    resp = client.request(method, path, json=body)
    assert resp.status_code == 401


def test_embed_validation_uses_error_envelope(client: TestClient) -> None:
    resp = client.post("/internal/v1/embed", json={"texts": []}, headers=AUTH)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "VALIDATION_ERROR"
