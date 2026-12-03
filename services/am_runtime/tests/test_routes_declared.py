"""P1-NG-00: every runtime route from docs/plan/06 §1.1-1.2 is declared, guarded and returns 501."""

from uuid import uuid4

import pytest
from am_runtime.app import create_app
from am_runtime.settings import Settings
from fastapi.testclient import TestClient

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}

CONTAINER = {
    "run_id": str(uuid4()),
    "attempt": 1,
    "image_ref": "localhost:5001/agents/echo@sha256:" + "a" * 64,
    "env": {
        "PLATFORM_BROKER_URL": "http://broker:8100",
        "PLATFORM_RUN_TOKEN": "x",
        "PLATFORM_RUN_ID": "x",
        "PLATFORM_ATTEMPT": "1",
    },
    "resources": {"cpu": 0.5, "memory_mb": 512},
    "deadline_s": 3600,
}
BUILD = {
    "version_id": str(uuid4()),
    "agent_slug": "echo",
    "version": "0.1.0",
    "bundle_path": "bundles/echo.tar.gz",
    "entrypoint_module": "echo",
}
ROUTES = [
    ("POST", "/internal/v1/containers", CONTAINER),
    ("GET", "/internal/v1/containers/am-run-x-1", None),
    ("GET", "/internal/v1/containers/am-run-x-1/logs?tail=10", None),
    ("POST", "/internal/v1/containers/am-run-x-1/stop", {"grace_s": 5}),
    ("DELETE", "/internal/v1/containers/am-run-x-1", None),
    ("GET", "/internal/v1/capacity", None),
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


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        *ROUTES,
        ("POST", "/internal/v1/builds", BUILD),
        ("GET", "/internal/v1/builds/b1", None),
        ("GET", "/internal/v1/builds/b1/log", None),
    ],
)
def test_route_requires_internal_token(
    client: TestClient, method: str, path: str, body: dict[str, object] | None
) -> None:
    resp = client.request(method, path, json=body)
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHENTICATED"


def test_logs_tail_out_of_range_is_validation_error(client: TestClient) -> None:
    resp = client.get("/internal/v1/containers/am-run-x-1/logs?tail=5000", headers=AUTH)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "VALIDATION_ERROR"


def test_builds_report_failed_until_implemented(client: TestClient) -> None:
    first = client.post("/internal/v1/builds", json=BUILD, headers=AUTH)
    assert first.status_code == 202
    assert first.json()["state"] == "queued"
    again = client.post("/internal/v1/builds", json=BUILD, headers=AUTH)
    assert again.json()["build_id"] == first.json()["build_id"]  # idempotent by version_id
    build_id = first.json()["build_id"]
    status = client.get(f"/internal/v1/builds/{build_id}", headers=AUTH).json()
    assert status["state"] == "failed"
    assert status["version_id"] == BUILD["version_id"]
    assert "not implemented" in status["error"]
    log = client.get(f"/internal/v1/builds/{build_id}/log", headers=AUTH)
    assert log.status_code == 200 and "not implemented" in log.text


def test_unknown_build_is_not_found(client: TestClient) -> None:
    for path in ("/internal/v1/builds/nope", "/internal/v1/builds/nope/log"):
        resp = client.get(path, headers=AUTH)
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "NOT_FOUND"
