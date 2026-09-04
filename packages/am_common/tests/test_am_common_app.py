from am_common.app import create_base_app
from am_common.auth import internal_token_dependency
from am_common.errors import ApiError
from am_common.logging import redact
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel


class Body(BaseModel):
    name: str


def _app() -> FastAPI:
    app = create_base_app("test", "0.0.0")

    @app.post("/things")
    async def things(body: Body) -> dict[str, str]:
        return {"name": body.name}

    @app.get("/boom")
    async def boom() -> None:
        raise ApiError(409, "CONFLICT_THING", "nope", {"x": 1})

    @app.get("/internal", dependencies=[Depends(internal_token_dependency("secret-token"))])
    async def internal() -> dict[str, str]:
        return {"ok": "yes"}

    return app


def test_validation_envelope() -> None:
    r = TestClient(_app()).post("/things", json={})
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR"
    assert err["details"]["errors"][0]["path"] == "/name"
    assert err["request_id"]


def test_api_error_and_request_id_echo() -> None:
    r = TestClient(_app()).get("/boom", headers={"X-Request-Id": "abc"})
    assert r.status_code == 409
    assert r.json()["error"] == {
        "code": "CONFLICT_THING",
        "message": "nope",
        "details": {"x": 1},
        "request_id": "abc",
    }
    assert r.headers["X-Request-Id"] == "abc"


def test_internal_token() -> None:
    c = TestClient(_app())
    assert c.get("/internal").json()["error"]["code"] == "UNAUTHENTICATED"
    assert c.get("/internal", headers={"Authorization": "Bearer secret-token"}).status_code == 200


def test_not_found_envelope() -> None:
    assert TestClient(_app()).get("/nope").json()["error"]["code"] == "NOT_FOUND"


def test_redact() -> None:
    assert redact({"api_key": "x", "nested": [{"Password": "y", "ok": 1}]}) == {
        "api_key": "[REDACTED]",
        "nested": [{"Password": "[REDACTED]", "ok": 1}],
    }
