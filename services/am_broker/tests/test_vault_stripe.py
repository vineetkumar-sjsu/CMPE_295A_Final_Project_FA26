"""P2-SP-02: vault crypto (05 §9 test 5), secrets endpoint, live Stripe (test 6), no secret logs."""

from __future__ import annotations

import base64
import json
import logging
import os
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from am_broker.crypto import Vault, VaultError, parse_master_keys
from am_broker.testing import TOKEN, BrokerHarness, FakeRun, ServerThread
from am_contracts.broker_internal import SecretsRequest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

K1 = base64.b64encode(b"\x01" * 32).decode()
K2 = base64.b64encode(b"\x02" * 32).decode()
KEYS = f"1:{K1},2:{K2}"
API_KEY = "sk_test_" + "A1b2C3d4E5f6G7h8"
STRIPE = "https://api.stripe.com"
TENANT = str(uuid.uuid4())


# --- 5. crypto ---------------------------------------------------------------------------


def test_round_trip_and_wire_format() -> None:
    v = Vault(f"1:{K1}", 1)
    ct, ver = v.encrypt(TENANT, "stripe", {"api_key": API_KEY})
    assert ver == 1
    raw = base64.b64decode(ct)
    assert len(raw) == 12 + len(json.dumps({"api_key": API_KEY}, separators=(",", ":"))) + 16
    assert API_KEY.encode() not in raw
    assert v.decrypt(TENANT, "stripe", ct, 1) == {"api_key": API_KEY}
    assert v.encrypt(TENANT, "stripe", {"api_key": API_KEY})[0] != ct  # fresh nonce


@pytest.mark.parametrize(
    ("tenant", "connector"), [(str(uuid.uuid4()), "stripe"), (TENANT, "helpdesk")]
)
def test_wrong_aad_fails(tenant: str, connector: str) -> None:
    v = Vault(f"1:{K1}", 1)
    ct, _ = v.encrypt(TENANT, "stripe", {"api_key": API_KEY})
    with pytest.raises(VaultError):
        v.decrypt(tenant, connector, ct, 1)


def test_tampered_or_unknown_version_fails() -> None:
    v = Vault(f"1:{K1}", 1)
    ct, _ = v.encrypt(TENANT, "stripe", {"api_key": API_KEY})
    raw = bytearray(base64.b64decode(ct))
    raw[20] ^= 1
    with pytest.raises(VaultError):
        v.decrypt(TENANT, "stripe", base64.b64encode(raw).decode(), 1)
    with pytest.raises(VaultError):
        v.decrypt(TENANT, "stripe", ct, 7)
    with pytest.raises(VaultError):
        v.decrypt(TENANT, "stripe", "not base64!!", 1)


def test_key_rotation_decrypts_v1_while_v2_is_active() -> None:
    old = Vault(f"1:{K1}", 1)
    ct_v1, _ = old.encrypt(TENANT, "stripe", {"api_key": API_KEY})
    rotated = Vault(KEYS, 2)
    assert rotated.decrypt(TENANT, "stripe", ct_v1, 1) == {"api_key": API_KEY}
    ct_v2, ver = rotated.encrypt(TENANT, "stripe", {"api_key": API_KEY})
    assert ver == 2
    with pytest.raises(VaultError):
        old.decrypt(TENANT, "stripe", ct_v2, 2)


@pytest.mark.parametrize("spec", ["1:abc", f"x:{K1}", "1", f"1:{base64.b64encode(b'x').decode()}"])
def test_bad_master_keys(spec: str) -> None:
    with pytest.raises(ValueError):
        parse_master_keys(spec)
    with pytest.raises(ValueError):
        Vault(f"1:{K1}", 2)  # active version without a key


# --- a fake Stripe (like stripe-mock): real HTTP, so no test can reach api.stripe.com ------


class FakeStripe:
    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], tuple[int, Any]] = {}
        self.requests: list[dict[str, Any]] = []
        app = FastAPI()

        @app.api_route("/{path:path}", methods=["GET", "POST"])
        async def any_route(path: str, request: Request) -> JSONResponse:
            body = (await request.body()).decode()
            self.requests.append(
                {
                    "method": request.method,
                    "path": "/" + path,
                    "params": dict(request.query_params),
                    "headers": dict(request.headers),
                    "body": body,
                }
            )
            status, payload = self.routes.get(
                (request.method, "/" + path),
                (
                    404,
                    {
                        "error": {
                            "type": "invalid_request_error",
                            "code": "resource_missing",
                            "message": "no route",
                        }
                    },
                ),
            )
            if isinstance(payload, Exception):
                raise payload
            return JSONResponse(status_code=status, content=payload)

        self.server = ServerThread(app).start()
        self.url = self.server.url

    def on(self, method: str, path: str, status: int, payload: Any) -> None:
        self.routes[(method, path)] = (status, payload)

    def last(self, path: str) -> dict[str, Any]:
        return [r for r in self.requests if r["path"] == path][-1]

    def calls(self, path: str) -> int:
        return sum(r["path"] == path for r in self.requests)


@pytest.fixture(scope="module")
def fake_stripe() -> Iterator[FakeStripe]:
    fs = FakeStripe()
    yield fs
    fs.server.stop()


@pytest.fixture
def stripe_api(fake_stripe: FakeStripe) -> FakeStripe:
    fake_stripe.routes.clear()
    fake_stripe.requests.clear()
    return fake_stripe


# --- secrets endpoint ----------------------------------------------------------------------


@pytest.fixture
def h(fake_stripe: FakeStripe) -> Iterator[BrokerHarness]:
    harness = BrokerHarness(master_keys=KEYS, stripe_api_base=fake_stripe.url)
    yield harness
    harness.close()


def _secret(h: BrokerHarness, api_key: str = API_KEY, verify: bool = True) -> httpx.Response:
    return h.internal.post(
        "/internal/v1/secrets",
        json={
            "tenant_id": TENANT,
            "connector": "stripe",
            "auth_kind": "api_key",
            "plaintext": {"api_key": api_key},
            "verify": verify,
        },
    )


def _err(r: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert r.status_code == status, r.text
    body: dict[str, Any] = r.json()["error"]
    assert body["code"] == code
    return body


@pytest.mark.parametrize("status", [200, 403])
def test_secret_verified_and_encrypted(
    h: BrokerHarness, stripe_api: FakeStripe, status: int
) -> None:
    stripe_api.on("GET", "/v1/customers", status, {"object": "list", "data": []})
    r = _secret(h)
    assert r.status_code == 200, r.text
    out = r.json()
    assert (
        out["verified"] is True and out["key_version"] == 1
    )  # harness default active version and out["error_code"] is None
    probe = stripe_api.last("/v1/customers")
    assert probe["headers"]["authorization"] == f"Bearer {API_KEY}"
    assert probe["params"]["limit"] == "1"
    assert Vault(KEYS, 1).decrypt(TENANT, "stripe", out["ciphertext_b64"], 1) == {
        "api_key": API_KEY
    }


def test_secret_401_is_not_verified(h: BrokerHarness, stripe_api: FakeStripe) -> None:
    stripe_api.on("GET", "/v1/customers", 401, {})
    out = _secret(h).json()
    assert out["verified"] is False and out["error_code"] == "CREDENTIAL_INVALID"
    assert out["ciphertext_b64"] == ""


def test_secret_key_rules(h: BrokerHarness, stripe_api: FakeStripe) -> None:
    _err(_secret(h, "sk_live_" + "x" * 20), 422, "LIVE_KEY_NOT_ALLOWED")
    _err(_secret(h, "rk_live_" + "x" * 20), 422, "LIVE_KEY_NOT_ALLOWED")
    _err(_secret(h, "sk_test_short"), 422, "VALIDATION_ERROR")
    _err(_secret(h, "pk_test_" + "x" * 20), 422, "VALIDATION_ERROR")
    r = h.internal.post(
        "/internal/v1/secrets",
        json={
            "tenant_id": TENANT,
            "connector": "helpdesk",
            "auth_kind": "api_key",
            "plaintext": {"api_key": API_KEY},
        },
    )
    _err(r, 422, "VALIDATION_ERROR")
    assert stripe_api.requests == []  # rejected before any call


def test_secret_without_verify_makes_no_call(h: BrokerHarness, stripe_api: FakeStripe) -> None:
    assert _secret(h, verify=False).json()["verified"] is True
    assert stripe_api.requests == []


def test_secret_stripe_errors_are_502(h: BrokerHarness, stripe_api: FakeStripe) -> None:
    stripe_api.on("GET", "/v1/customers", 500, {"error": {"message": "boom"}})
    _err(_secret(h), 502, "UPSTREAM_ERROR")


def test_secret_stripe_unreachable_is_502() -> None:
    harness = BrokerHarness(master_keys=KEYS, stripe_api_base="http://127.0.0.1:9")
    try:
        _err(_secret(harness), 502, "UPSTREAM_ERROR")
    finally:
        harness.close()


def test_secrets_without_vault_is_501() -> None:
    harness = BrokerHarness()
    try:
        _err(_secret(harness), 501, "NOT_IMPLEMENTED")
    finally:
        harness.close()


def test_secrets_never_logged(
    h: BrokerHarness,
    stripe_api: FakeStripe,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    caplog.set_level(logging.DEBUG)
    stripe_api.on("GET", "/v1/customers", 401, {})
    _secret(h)
    _secret(h, "sk_live_" + API_KEY[8:])
    run = LiveRun(h, LIVE_CAPS)
    stripe_api.on(
        "GET",
        "/v1/customers",
        403,
        {"error": {"type": "invalid_request_error", "message": "restricted"}},
    )
    assert run.tool("stripe.find_customer", {"email": "ann@example.com"}).status_code == 422
    out, errout = capfd.readouterr()
    for text in (caplog.text, out, errout):
        assert API_KEY[8:] not in text  # neither the key nor its secret part


# --- 6. live Stripe ------------------------------------------------------------------------


class LiveRun:
    def __init__(self, h: BrokerHarness, caps: tuple[str, ...]) -> None:
        ct, ver = Vault(KEYS, 2).encrypt(TENANT, "stripe", {"api_key": API_KEY})
        self.fake = FakeRun(
            agent_slug="live-agent",
            mode="configurable",
            connections=frozenset({"stripe"}),
            workspace_id=h.create_workspace(),
            secrets={
                "stripe": {
                    "ciphertext_b64": ct,
                    "key_version": ver,
                    "tenant_id": TENANT,
                    "connector": "stripe",
                }
            },
        )
        h.control.runs[self.fake.id] = self.fake
        self.h = h
        token = h.mint(self.fake, caps)
        self.http = httpx.Client(
            base_url=h.server.url, timeout=30, headers={"Authorization": f"Bearer {token}"}
        )
        r = self.http.post(
            "/sdk/v1/handshake",
            json={"protocol": "v1", "sdk_version": "t", "agent_slug": "live-agent"},
        )
        assert r.status_code == 200, r.text

    def tool(self, name: str, args: dict[str, Any], key: str | None = None) -> httpx.Response:
        body: dict[str, Any] = {"args": args}
        if key:
            body["idempotency_key"] = key
        return self.http.post(f"/sdk/v1/tools/{name}", json=body)

    def last_call(self) -> dict[str, Any]:
        return [t for t in self.h.control.tool_calls.values() if t["run_id"] == self.fake.id][-1]


LIVE_CAPS = (
    "tool:stripe.find_customer",
    "tool:stripe.get_customer",
    "tool:stripe.list_charges",
    "tool:stripe.create_refund",
    "tool:stripe.list_products",
)


def _cus(**kw: Any) -> dict[str, Any]:
    return {
        "id": "cus_123",
        "object": "customer",
        "email": "ann@example.com",
        "name": "Ann",
        "created": 1764547200,
        "address": {
            "country": "US",
            "state": "CA",
            "postal_code": "94016",
            "city": None,
            "line1": None,
            "line2": None,
        },
        **kw,
    }


def _list(data: list[dict[str, Any]], url: str) -> dict[str, Any]:
    return {"object": "list", "data": data, "has_more": False, "url": url}


def test_live_find_and_get_customer(h: BrokerHarness, stripe_api: FakeStripe) -> None:
    run = LiveRun(h, LIVE_CAPS)
    stripe_api.on("GET", "/v1/customers", 200, _list([_cus()], "/v1/customers"))
    r = run.tool("stripe.find_customer", {"email": "ann@example.com"})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["customer"] == {
        "id": "cus_123",
        "email": "ann@example.com",
        "name": "Ann",
        "address": {"country": "US", "state": "CA", "postal_code": "94016"},
        "created_at": "2025-12-01T00:00:00Z",
    }
    req = stripe_api.last("/v1/customers")
    assert req["params"] == {"email": "ann@example.com", "limit": "1"}
    assert req["headers"]["authorization"] == f"Bearer {API_KEY}"
    tc = run.last_call()
    assert tc["backend"] == "live" and tc["args_redacted"] == {"email": "a***@example.com"}

    stripe_api.on("GET", "/v1/customers", 200, _list([], "/v1/customers"))
    assert run.tool("stripe.find_customer", {"email": "x@y.z"}).json()["result"] == {
        "customer": None
    }

    stripe_api.on("GET", "/v1/customers/cus_123", 200, _cus(address=None))
    got = run.tool("stripe.get_customer", {"customer_id": "cus_123"}).json()["result"]
    assert got["customer"]["address"] is None
    stripe_api.on(
        "GET",
        "/v1/customers/cus_nope",
        404,
        {
            "error": {
                "type": "invalid_request_error",
                "code": "resource_missing",
                "message": "No such customer: 'cus_nope'",
            }
        },
    )
    r = run.tool("stripe.get_customer", {"customer_id": "cus_nope"})
    assert r.status_code == 422 and r.json()["error"]["details"]["tool_code"] == "NOT_FOUND"


def test_live_list_charges(h: BrokerHarness, stripe_api: FakeStripe) -> None:
    run = LiveRun(h, LIVE_CAPS)
    stripe_api.on("GET", "/v1/customers/cus_123", 200, _cus())
    stripe_api.on(
        "GET",
        "/v1/charges",
        200,
        _list(
            [
                {
                    "id": "ch_1",
                    "object": "charge",
                    "customer": "cus_123",
                    "amount": 2900,
                    "amount_refunded": 900,
                    "currency": "usd",
                    "description": "Pro plan",
                    "status": "succeeded",
                    "created": 1764547200,
                },
                {
                    "id": "ch_2",
                    "object": "charge",
                    "customer": "cus_123",
                    "amount": 100,
                    "amount_refunded": 0,
                    "currency": "usd",
                    "description": None,
                    "status": "failed",
                    "created": 1764547200,
                },
            ],
            "/v1/charges",
        ),
    )
    r = run.tool("stripe.list_charges", {"customer_id": "cus_123"})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["charges"] == [
        {
            "id": "ch_1",
            "customer_id": "cus_123",
            "amount_cents": 2900,
            "currency": "usd",
            "description": "Pro plan",
            "status": "succeeded",
            "refunded_cents": 900,
            "created_at": "2025-12-01T00:00:00Z",
        }
    ]
    assert stripe_api.last("/v1/charges")["params"] == {"customer": "cus_123", "limit": "10"}


def test_live_refund_uses_run_scoped_idempotency_key(
    h: BrokerHarness, stripe_api: FakeStripe
) -> None:
    run = LiveRun(h, LIVE_CAPS)
    stripe_api.on(
        "POST",
        "/v1/refunds",
        200,
        {"id": "re_1", "object": "refund", "amount": 2900, "charge": "ch_1", "status": "succeeded"},
    )
    r = run.tool(
        "stripe.create_refund",
        {"charge_id": "ch_1", "amount_cents": 2900, "reason": "requested_by_customer"},
        "refund-ch_1",
    )
    assert r.status_code == 200, r.text
    assert r.json()["result"] == {"refund_id": "re_1", "status": "succeeded", "amount_cents": 2900}
    req = stripe_api.last("/v1/refunds")
    assert req["headers"]["idempotency-key"] == f"{run.fake.id}:refund-ch_1"
    form = dict(x.split("=") for x in req["body"].split("&"))
    assert form == {"charge": "ch_1", "amount": "2900", "reason": "requested_by_customer"}
    tc = run.last_call()
    assert (tc["backend"], tc["status"], tc["amount_cents"]) == ("live", "ok", 2900)


@pytest.mark.parametrize(
    ("status", "error", "tool_code"),
    [
        (
            403,
            {"type": "invalid_request_error", "message": "restricted key lacks rak_refund"},
            "PROVIDER_ERROR",
        ),
        (
            401,
            {"type": "invalid_request_error", "message": "Invalid API Key provided"},
            "PROVIDER_ERROR",
        ),
        (
            400,
            {
                "type": "invalid_request_error",
                "code": "charge_already_refunded",
                "message": "Charge ch_1 has already been refunded.",
            },
            "CONFLICT",
        ),
        (
            400,
            {"type": "invalid_request_error", "param": "reason", "message": "Invalid reason"},
            "INVALID_ARGS",
        ),
    ],
)
def test_live_refund_errors(
    h: BrokerHarness, stripe_api: FakeStripe, status: int, error: dict[str, Any], tool_code: str
) -> None:
    run = LiveRun(h, LIVE_CAPS)
    stripe_api.on("POST", "/v1/refunds", status, {"error": error})
    r = run.tool(
        "stripe.create_refund",
        {"charge_id": "ch_1", "amount_cents": 100, "reason": "duplicate"},
        "k",
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["details"]["tool_code"] == tool_code
    assert (run.last_call()["status"], run.last_call()["error_code"]) == ("error", tool_code)


def test_live_stripe_down_is_502(h: BrokerHarness, stripe_api: FakeStripe) -> None:
    run = LiveRun(h, LIVE_CAPS)
    stripe_api.on("GET", "/v1/customers", 503, {"error": {"type": "api_error", "message": "down"}})
    r = run.tool("stripe.find_customer", {"email": "a@b.c"})
    assert r.status_code == 502 and r.json()["error"]["code"] == "UPSTREAM_ERROR"


def test_live_list_products(h: BrokerHarness, stripe_api: FakeStripe) -> None:
    run = LiveRun(h, LIVE_CAPS)
    stripe_api.on(
        "GET",
        "/v1/products",
        200,
        _list(
            [
                {
                    "id": "prod_1",
                    "object": "product",
                    "name": "Pro",
                    "active": True,
                    "metadata": {"market_key": "pro"},
                    "default_price": {
                        "id": "price_1",
                        "object": "price",
                        "unit_amount": 2900,
                        "recurring": {"interval": "month"},
                    },
                },
                {
                    "id": "prod_2",
                    "object": "product",
                    "name": "Pack",
                    "active": True,
                    "metadata": {},
                    "default_price": {
                        "id": "price_2",
                        "object": "price",
                        "unit_amount": 1900,
                        "recurring": None,
                    },
                },
                {
                    "id": "prod_3",
                    "object": "product",
                    "name": "No price",
                    "active": True,
                    "metadata": {},
                    "default_price": None,
                },
            ],
            "/v1/products",
        ),
    )
    r = run.tool("stripe.list_products", {})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["products"] == [
        {
            "id": "prod_1",
            "name": "Pro",
            "market_key": "pro",
            "active": True,
            "default_price": {
                "id": "price_1",
                "unit_amount_cents": 2900,
                "recurring_interval": "month",
            },
        },
        {
            "id": "prod_2",
            "name": "Pack",
            "market_key": "prod_2",
            "active": True,
            "default_price": {
                "id": "price_2",
                "unit_amount_cents": 1900,
                "recurring_interval": None,
            },
        },
    ]
    params = stripe_api.last("/v1/products")["params"]
    assert params["active"] == "true" and params["expand[0]"] == "data.default_price"
    assert params["limit"] == "20"


def test_undecryptable_secret_is_provider_error(h: BrokerHarness, stripe_api: FakeStripe) -> None:
    run = LiveRun(h, LIVE_CAPS)
    run.fake.secrets["stripe"]["tenant_id"] = str(uuid.uuid4())  # wrong AAD
    r = run.tool("stripe.find_customer", {"email": "a@b.c"})
    assert r.status_code == 422 and r.json()["error"]["details"]["tool_code"] == "PROVIDER_ERROR"
    assert stripe_api.requests == []


def test_harness_never_targets_real_stripe() -> None:
    assert "api.stripe.com" not in BrokerHarness.__init__.__defaults__.__repr__()  # type: ignore[union-attr]
    assert TOKEN and os.environ.get("AM_BROKER_MASTER_KEYS", "") != KEYS and SecretsRequest
