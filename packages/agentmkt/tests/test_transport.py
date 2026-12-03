"""P1-NG-02: BrokerClient retries, outage budget and error mapping (07 §3.3)."""

import httpx
import pytest
from agentmkt.errors import (
    ActionRejected,
    AgentError,
    ApprovalPending,
    BrokerError,
    BrokerUnavailable,
    Cancelled,
    InputTimeout,
    ModelUnavailable,
    NeedsConnection,
    PermissionDenied,
    PolicyDenied,
    StructuredOutputInvalid,
    ToolError,
)
from agentmkt.testing import FakeBroker, VirtualClock, error
from agentmkt.transport import BrokerClient


def client(fb: FakeBroker, vc: VirtualClock) -> BrokerClient:
    return BrokerClient(
        "http://broker:8100",
        "tok",
        transport=fb.transport(),
        sleep=vc.sleep,
        clock=vc.clock,
        jitter=lambda: 0.0,
    )


async def test_headers_and_json() -> None:
    fb, vc = FakeBroker(), VirtualClock()
    seen: list[httpx.Request] = []

    def h(req: httpx.Request) -> dict[str, object]:
        seen.append(req)
        return {"ok": True}

    fb.on("GET", "/sdk/v1/tools", h)
    assert await client(fb, vc).request("GET", "/sdk/v1/tools") == {"ok": True}
    req = seen[0]
    assert req.headers["Authorization"] == "Bearer tok"
    assert req.headers["User-Agent"].startswith("agentmkt-sdk/")
    assert len(req.headers["X-Request-Id"]) == 36


@pytest.mark.parametrize("outage_s", [6.0, 20.0])
async def test_short_outage_is_absorbed(outage_s: float) -> None:
    fb, vc = FakeBroker(), VirtualClock()

    def flaky(req: httpx.Request) -> object:
        if vc.now < outage_s:
            raise httpx.ConnectError("down", request=req)
        return {"ok": True}

    fb.on("GET", "/sdk/v1/tools", flaky)
    assert await client(fb, vc).request("GET", "/sdk/v1/tools") == {"ok": True}
    assert vc.sleeps[:4] == [0.5, 1.0, 2.0, 4.0] and max(vc.sleeps) == 4.0


async def test_long_outage_raises_broker_unavailable() -> None:
    fb, vc = FakeBroker(), VirtualClock()
    fb.down = True
    with pytest.raises(BrokerUnavailable) as exc:
        await client(fb, vc).request("GET", "/sdk/v1/tools")
    assert exc.value.retryable is True
    assert 25.0 <= vc.now < 30.0


@pytest.mark.parametrize("status", [502, 503, 504])
async def test_retryable_statuses(status: int) -> None:
    fb, vc = FakeBroker(), VirtualClock()
    replies = iter([error(status, "UPSTREAM_ERROR"), {"ok": 1}])
    fb.on("GET", "/x", lambda r: next(replies))
    assert await client(fb, vc).request("GET", "/x") == {"ok": 1}
    assert len(fb.calls) == 2


async def test_429_honours_retry_after_capped_at_10s() -> None:
    fb, vc = FakeBroker(), VirtualClock()
    replies = iter(
        [
            httpx.Response(
                429, headers={"Retry-After": "3"}, json={"error": {"code": "RATE_LIMITED"}}
            ),
            httpx.Response(
                429, headers={"Retry-After": "60"}, json={"error": {"code": "RATE_LIMITED"}}
            ),
            httpx.Response(200, json={"ok": 1}),
        ]
    )
    fb.on("GET", "/x", lambda r: next(replies))
    await client(fb, vc).request("GET", "/x")
    assert vc.sleeps == [3.0, 10.0]


async def test_budget_exceeded_is_not_retried() -> None:
    fb, vc = FakeBroker(), VirtualClock()
    fb.on("POST", "/sdk/v1/llm/chat", lambda r: error(429, "BUDGET_EXCEEDED"))
    with pytest.raises(BrokerError) as exc:
        await client(fb, vc).request("POST", "/sdk/v1/llm/chat", json={})
    assert exc.value.code == "BUDGET_EXCEEDED" and len(fb.calls) == 1


async def test_model_unavailable_retried_twice_then_raised() -> None:
    fb, vc = FakeBroker(), VirtualClock()
    fb.on("POST", "/sdk/v1/llm/chat", lambda r: error(503, "MODEL_UNAVAILABLE"))
    with pytest.raises(ModelUnavailable) as exc:
        await client(fb, vc).request("POST", "/sdk/v1/llm/chat", json={})
    assert len(fb.calls) == 3 and exc.value.retryable is True


@pytest.mark.parametrize(
    ("status", "code", "details", "exc_type"),
    [
        (403, "CAPABILITY_DENIED", {}, PermissionDenied),
        (403, "POLICY_DENIED", {"reason_code": "SPEND_CAP_EXCEEDED"}, PolicyDenied),
        (409, "ACTION_REJECTED", {"input_request_id": "r1"}, ActionRejected),
        (409, "APPROVAL_EXPIRED", {}, InputTimeout),
        (409, "APPROVAL_PENDING", {"input_request_id": "r1"}, ApprovalPending),
        (422, "TOOL_ERROR", {"tool_code": "NOT_FOUND"}, ToolError),
        (404, "UNKNOWN_TOOL", {}, ToolError),
        (409, "NEEDS_CONNECTION", {}, NeedsConnection),
        (409, "RUN_CANCELLED", {}, Cancelled),
        (409, "ATTEMPT_SUPERSEDED", {}, Cancelled),
        (422, "STRUCTURED_OUTPUT_INVALID", {"raw": "not json"}, StructuredOutputInvalid),
        (422, "VALIDATION_ERROR", {}, AgentError),
        (422, "IDEMPOTENCY_KEY_REQUIRED", {}, AgentError),
        (401, "UNAUTHENTICATED", {}, BrokerError),
    ],
)
async def test_error_mapping(
    status: int, code: str, details: dict[str, str], exc_type: type[BaseException]
) -> None:
    fb, vc = FakeBroker(), VirtualClock()
    fb.on("POST", "/x", lambda r: error(status, code, **details))
    with pytest.raises(exc_type) as exc:
        await client(fb, vc).request("POST", "/x", json={})
    e = exc.value
    if isinstance(e, PolicyDenied):
        assert e.reason_code == "SPEND_CAP_EXCEEDED"
    if isinstance(e, ToolError) and code == "TOOL_ERROR":
        assert e.tool_code == "NOT_FOUND"
    if isinstance(e, StructuredOutputInvalid):
        assert e.raw == "not json"
    if isinstance(e, ApprovalPending):
        assert e.input_request_id == "r1"
    if type(e) is AgentError:
        assert e.code == code
    assert len(fb.calls) == 1  # client errors are never retried


async def test_non_json_error_body() -> None:
    fb, vc = FakeBroker(), VirtualClock()
    fb.on("GET", "/x", lambda r: httpx.Response(500, text="boom"))
    with pytest.raises(BrokerError) as exc:
        await client(fb, vc).request("GET", "/x")
    assert exc.value.code == "HTTP_500"


async def test_token_swap_applies_to_next_request() -> None:
    fb, vc = FakeBroker(), VirtualClock()
    fb.on("GET", "/x", lambda r: {})
    c = client(fb, vc)
    await c.request("GET", "/x")
    c.token = "new"
    await c.request("GET", "/x")
    assert fb.tokens == ["Bearer tok", "Bearer new"]
