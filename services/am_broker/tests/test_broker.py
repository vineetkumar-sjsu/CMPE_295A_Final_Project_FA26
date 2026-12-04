"""Broker tests required by docs/plan/05 §9 (1-4, 7) plus reporting, refresh and LLM usage.

Everything runs against the real broker app over HTTP, with `am_broker.testing.BrokerHarness`
providing a fake control-api, the mock-mode llm-gateway and a real demo-saas in-process.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import jwt
import pytest
from am_broker.executor import approval_key, effect_hash, redact_args, render_title
from am_broker.testing import RUN_TOKEN_KEY, TOKEN, BrokerHarness, FakeRun
from am_broker.tokens import mint
from fastapi import FastAPI
from fastapi.responses import JSONResponse

ALL = (
    "llm:mock",
    "input:ask",
    "knowledge:search",
    "tool:helpdesk.list_tickets",
    "tool:helpdesk.get_ticket",
    "tool:helpdesk.reply_ticket",
    "tool:helpdesk.escalate_ticket",
    "tool:stripe.find_customer",
    "tool:stripe.create_refund",
    "tool:tax.lookup_rate",
)


class Run:
    def __init__(self, h: BrokerHarness, caps: tuple[str, ...] = ALL, **kw: Any) -> None:
        self.h = h
        self.fake = FakeRun(
            agent_slug=kw.pop("agent_slug", "test-agent"),
            workspace_id=kw.pop("workspace_id", None) or h.create_workspace(),
            **kw,
        )
        h.control.runs[self.fake.id] = self.fake
        self.token = h.mint(self.fake, caps)
        self.http = httpx.Client(
            base_url=h.server.url, headers={"Authorization": f"Bearer {self.token}"}, timeout=30
        )

    def post(self, path: str, body: Any = None, **kw: Any) -> httpx.Response:
        return self.http.post(path, json=body if body is not None else {}, **kw)

    def tool(self, name: str, args: dict[str, Any], key: str | None = None) -> httpx.Response:
        body: dict[str, Any] = {"args": args}
        if key:
            body["idempotency_key"] = key
        return self.post(f"/sdk/v1/tools/{name}", body)

    def handshake(self) -> dict[str, Any]:
        r = self.post(
            "/sdk/v1/handshake",
            {"protocol": "v1", "sdk_version": "t", "agent_slug": self.fake.agent_slug},
        )
        assert r.status_code == 200, r.text
        data: dict[str, Any] = r.json()
        return data

    def calls(self) -> list[dict[str, Any]]:
        return [tc for tc in self.h.control.tool_calls.values() if tc["run_id"] == self.fake.id]


def err(r: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert r.status_code == status, r.text
    body: dict[str, Any] = r.json()["error"]
    assert body["code"] == code, body
    return body


@pytest.fixture(scope="module")
def h() -> Iterator[BrokerHarness]:
    harness = BrokerHarness()
    yield harness
    harness.close()


@pytest.fixture
def run(h: BrokerHarness) -> Run:
    r = Run(h)
    r.handshake()
    return r


# --- 1. tokens --------------------------------------------------------------------------


def _claims(r: Run) -> dict[str, Any]:
    return {
        "sub": r.fake.id,
        "att": 1,
        "tid": r.fake.tenant_id,
        "iid": r.fake.installation_id,
        "avid": str(uuid.uuid4()),
        "agt": "test-agent",
        "mode": "ready_to_use",
        "caps": list(ALL),
    }


def test_bad_tokens_are_401(h: BrokerHarness, run: Run) -> None:
    url = f"{h.server.url}/sdk/v1/heartbeat"
    good = run.token
    head, payload, sig = good.split(".")
    tampered = f"{head}.{payload}.{sig[:-2]}{'AA' if sig[-2:] != 'AA' else 'BB'}"
    expired, _ = mint(RUN_TOKEN_KEY, _claims(run), 60, now=int(time.time()) - 3600)
    wrong_aud = jwt.encode(
        {
            **_claims(run),
            "iss": "am-broker",
            "aud": "other",
            "exp": int(time.time()) + 600,
            "iat": int(time.time()),
        },
        RUN_TOKEN_KEY,
        algorithm="HS256",
    )
    wrong_key, _ = mint("another-key-0123456789abcdef0123456789", _claims(run), 600)
    for token in (tampered, expired, wrong_aud, wrong_key, "not-a-jwt"):
        r = httpx.post(url, json={}, headers={"Authorization": f"Bearer {token}"})
        err(r, 401, "UNAUTHENTICATED")
    err(httpx.post(url, json={}), 401, "UNAUTHENTICATED")


def test_superseded_attempt_is_409(run: Run) -> None:
    run.fake.attempt = 2
    err(run.tool("helpdesk.list_tickets", {}), 409, "ATTEMPT_SUPERSEDED")
    err(run.post("/sdk/v1/heartbeat"), 409, "ATTEMPT_SUPERSEDED")


def test_heartbeat_refreshes_short_lived_tokens(h: BrokerHarness) -> None:
    r = Run(h)
    r.handshake()
    assert "run_token" not in r.post("/sdk/v1/heartbeat").json()  # 2 h left: no refresh
    short = h.mint(r.fake, ALL, ttl_s=600)
    hb = httpx.post(
        f"{h.server.url}/sdk/v1/heartbeat", json={}, headers={"Authorization": f"Bearer {short}"}
    ).json()
    new = hb["run_token"]
    old_claims = jwt.decode(short, RUN_TOKEN_KEY, algorithms=["HS256"], audience="am-sdk")
    new_claims = jwt.decode(new, RUN_TOKEN_KEY, algorithms=["HS256"], audience="am-sdk")
    assert new_claims["exp"] - int(time.time()) > 7000
    assert new_claims["jti"] != old_claims["jti"]
    for k in ("sub", "att", "tid", "iid", "avid", "agt", "mode", "caps"):
        assert new_claims[k] == old_claims[k]
    ok = httpx.post(
        f"{h.server.url}/sdk/v1/heartbeat", json={}, headers={"Authorization": f"Bearer {new}"}
    )
    assert ok.status_code == 200


def test_run_token_endpoint(h: BrokerHarness, run: Run) -> None:
    body = {
        "run_id": run.fake.id,
        "attempt": 1,
        "tenant_id": run.fake.tenant_id,
        "installation_id": run.fake.installation_id,
        "agent_version_id": str(uuid.uuid4()),
        "agent_slug": "a",
        "mode": "ready_to_use",
        "capabilities": ["llm:mock"],
    }
    r = h.internal.post("/internal/v1/run-tokens", json=body)
    assert r.status_code == 200 and r.json()["expires_at"].endswith("Z")
    claims = jwt.decode(
        r.json()["token"],
        RUN_TOKEN_KEY,
        algorithms=["HS256"],
        audience="am-sdk",
        issuer="am-broker",
    )
    assert claims["sub"] == run.fake.id and claims["caps"] == ["llm:mock"]
    assert claims["exp"] - claims["iat"] == 7200
    assert h.internal.post("/internal/v1/run-tokens", json={**body, "ttl_s": 59}).status_code == 422
    r = h.internal.post("/internal/v1/run-tokens", json=body, headers={"Authorization": "Bearer x"})
    err(r, 401, "UNAUTHENTICATED")
    tools = h.internal.get("/internal/v1/tools").json()["items"]
    assert {t["name"] for t in tools} >= {"helpdesk.reply_ticket", "tax.lookup_rate"}


def test_handshake_gate(h: BrokerHarness) -> None:
    r = Run(h)
    r.fake.state = "succeeded"
    err(
        r.post(
            "/sdk/v1/handshake", {"protocol": "v1", "sdk_version": "t", "agent_slug": "test-agent"}
        ),
        409,
        "RUN_CANCELLED",
    )


# --- 2. capability matrix: 403 and nothing forwarded ------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        (
            "POST",
            "/sdk/v1/llm/chat",
            {"profile": "fast", "messages": [{"role": "user", "content": "x"}]},
        ),
        (
            "POST",
            "/sdk/v1/tools/helpdesk.reply_ticket",
            {
                "args": {"ticket_id": "t-1001", "body": "x", "new_status": "pending"},
                "idempotency_key": "k",
            },
        ),
        (
            "POST",
            "/sdk/v1/human/requests",
            {"key": "q", "title": "t", "prompt": "p", "schema": {"type": "object"}},
        ),
        ("POST", "/sdk/v1/knowledge/search", {"query": "x"}),
    ],
)
def test_missing_capability_is_403_and_not_forwarded(
    h: BrokerHarness, method: str, path: str, body: dict[str, Any]
) -> None:
    r = Run(h, caps=("tool:helpdesk.list_tickets",))
    r.handshake()
    h.transport.log.clear()
    resp = r.http.request(method, path, json=body)
    err(resp, 403, "CAPABILITY_DENIED")
    hosts = {host for host, _, _ in h.transport.log}
    assert "llm-gateway" not in hosts and "demo-saas" not in hosts
    control_paths = {p for host, _, p in h.transport.log if host == "control"}
    allowed = {f"/internal/v1/runs/{r.fake.id}/status", "/internal/v1/tool-calls"}
    assert control_paths <= allowed, control_paths
    if "/tools/" in path:  # the denial itself is reported (05 §3.3 step 2)
        (tc,) = r.calls()
        assert (tc["decision"], tc["status"], tc["error_code"]) == (
            "deny",
            "not_executed",
            "CAPABILITY_DENIED",
        )
    else:
        assert not r.calls()


def test_tools_list_is_restricted(h: BrokerHarness) -> None:
    r = Run(h, caps=("tool:helpdesk.get_ticket", "tool:helpdesk.list_tickets", "llm:mock"))
    names = [t["name"] for t in r.http.get("/sdk/v1/tools").json()["items"]]
    assert names == ["helpdesk.get_ticket", "helpdesk.list_tickets"]


# --- 3. tool algorithm ------------------------------------------------------------------


def test_validation_and_idempotency_errors_are_not_reported(run: Run) -> None:
    err(run.tool("helpdesk.reply_ticket", {"ticket_id": "t-1001"}, "k"), 422, "VALIDATION_ERROR")
    err(
        run.tool(
            "helpdesk.reply_ticket", {"ticket_id": "t-1001", "body": "x", "new_status": "pending"}
        ),
        422,
        "IDEMPOTENCY_KEY_REQUIRED",
    )
    err(run.tool("helpdesk.nope", {}), 404, "UNKNOWN_TOOL")
    assert run.calls() == []


def test_read_only_call_is_reported_with_redacted_args(run: Run) -> None:
    r = run.tool("stripe.find_customer", {"email": "ann.lee@example.com"})
    assert r.status_code == 200, r.text
    (tc,) = run.calls()
    assert tc["id"] == r.json()["tool_call_id"]
    assert tc["args_redacted"] == {"email": "a***@example.com"}
    assert (tc["decision"], tc["status"], tc["side_effect"], tc["backend"]) == (
        "allow",
        "ok",
        False,
        "sandbox",
    )
    assert tc["latency_ms"] is not None and len(tc["args_hash"]) == 64


def test_side_effect_call_reserves_then_finishes(run: Run) -> None:
    args = {"ticket_id": "t-1002", "body": "Hello", "new_status": "pending"}
    r = run.tool("helpdesk.reply_ticket", args, "reply-t-1002")
    assert r.status_code == 200, r.text
    (tc,) = run.calls()
    assert tc["id"] == r.json()["tool_call_id"]
    assert (tc["decision"], tc["status"], tc["idempotency_key"]) == ("allow", "ok", "reply-t-1002")
    state = run.h.workspace_state(run.fake.workspace_id or "")
    assert any(c["body"] == "Hello" for c in state["ticket_comments"])
    # The identical retry returns the stored result with no second effect or row.
    again = run.tool("helpdesk.reply_ticket", args, "reply-t-1002")
    assert again.json() == r.json()
    assert len(run.calls()) == 1
    state = run.h.workspace_state(run.fake.workspace_id or "")
    assert sum(c["body"] == "Hello" for c in state["ticket_comments"]) == 1


def test_backend_tool_error_maps_and_finishes_error(run: Run) -> None:
    run.tool("helpdesk.escalate_ticket", {"ticket_id": "t-1003", "note": "human"}, "esc")
    r = run.tool(
        "helpdesk.reply_ticket",
        {"ticket_id": "t-1003", "body": "x", "new_status": "solved"},
        "reply",
    )
    e = err(r, 422, "TOOL_ERROR")
    assert e["details"]["tool_code"] == "CONFLICT"
    last = run.calls()[-1]
    assert (last["tool"], last["status"], last["error_code"]) == (
        "helpdesk.reply_ticket",
        "error",
        "CONFLICT",
    )
    e = err(run.tool("helpdesk.get_ticket", {"ticket_id": "t-0"}), 422, "TOOL_ERROR")
    assert e["details"]["tool_code"] == "NOT_FOUND"
    assert run.calls()[-1]["status"] == "error"


def test_unreachable_backend_is_502_and_reservation_stays(h: BrokerHarness) -> None:
    r = Run(h, workspace_id="ws_00000000000000ff")  # no such workspace file
    r.handshake()
    e = err(
        r.tool(
            "helpdesk.reply_ticket",
            {"ticket_id": "t-1001", "body": "x", "new_status": "pending"},
            "k",
        ),
        502,
        "UPSTREAM_ERROR",
    )
    assert e["details"]["service"] == "demo-saas"
    (tc,) = r.calls()
    assert tc["status"] == "reserved"  # outcome unknown: control-api reconciles it


def test_local_backend_tax(run: Run) -> None:
    r = run.tool("tax.lookup_rate", {"country": "US", "region": "CA"})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["rate_bps"] == 725
    assert run.calls()[-1]["backend"] == "local"


def test_paused_installation(h: BrokerHarness) -> None:
    r = Run(h)
    r.handshake()
    r.fake.enabled = False
    err(r.tool("helpdesk.list_tickets", {}), 409, "RUN_CANCELLED")
    assert r.post("/sdk/v1/heartbeat").json()["cancel_requested"] is True


def test_needs_connection_passes_through(h: BrokerHarness) -> None:
    r = Run(h, mode="configurable", connections=frozenset())
    r.handshake()
    e = err(r.tool("stripe.find_customer", {"email": "a@b.c"}), 409, "NEEDS_CONNECTION")
    assert e["details"]["connector"] == "stripe"


# --- 4. approvals -----------------------------------------------------------------------


ALWAYS_REFUND = {
    "approval_rules": [
        {"tool": "stripe.create_refund", "fact": "amount_cents", "op": "gt", "value": 1000}
    ]
}


def _refund(r: Run, key: str, amount: int = 2900) -> httpx.Response:
    charges = r.h.workspace_state(r.fake.workspace_id or "")["charges"]
    charge = next(c["id"] for c in charges if c["amount_cents"] >= 2 * amount)
    return r.tool(
        "stripe.create_refund",
        {"charge_id": charge, "amount_cents": amount, "reason": "requested_by_customer"},
        key,
    )


def test_approval_request_content(h: BrokerHarness) -> None:
    r = Run(h, policy=ALWAYS_REFUND, agent_slug="support-refund")
    r.handshake()
    e = err(_refund(r, "refund-1"), 409, "APPROVAL_PENDING")
    (req,) = r.fake.input_requests.values()
    assert req["id"] == e["details"]["input_request_id"]
    assert req["kind"] == "policy" and req["attempt"] == 1
    assert req["key"].startswith("policy:stripe.create_refund:") and len(req["key"]) == 44
    assert req["title"].startswith("Refund $29.00 on charge ch_")
    assert req["prompt"].startswith("Support Refund wants to ")
    assert "greater than $10.00" in req["prompt"]
    assert req["schema"]["properties"]["choice"]["enum"] == ["approve", "reject"]
    kv, text = req["preview"]["blocks"]
    assert kv["type"] == "kv" and {"label": "amount_cents", "value": "$29.00"} in kv["items"]
    assert text["type"] == "text"
    assert "cannot be undone" in req["consequence"]
    (tc,) = r.calls()
    assert (tc["decision"], tc["status"], tc["amount_cents"]) == ("pending", "not_executed", 2900)
    # below the threshold: no approval
    assert _refund(r, "refund-small", 500).status_code == 200


def test_cancelled_approval_is_recreated(h: BrokerHarness) -> None:
    r = Run(h, policy=ALWAYS_REFUND)
    r.handshake()
    first = err(_refund(r, "refund-1"), 409, "APPROVAL_PENDING")["details"]["input_request_id"]
    (req,) = r.fake.input_requests.values()
    req["state"] = "cancelled"  # a new attempt after a crash
    again = err(_refund(r, "refund-1"), 409, "APPROVAL_PENDING")["details"]["input_request_id"]
    (req,) = r.fake.input_requests.values()
    assert again == first and req["state"] == "open"
    req.update(state="answered", answer={"choice": "approve"})
    done = _refund(r, "refund-1")
    assert done.status_code == 200, done.text
    assert [tc["decision"] for tc in r.calls()] == ["pending", "pending", "approved"]


def test_approval_keys() -> None:
    args = {"charge_id": "ch_1", "amount_cents": 100, "reason": "duplicate"}
    k1 = approval_key("stripe.create_refund", effect_hash("stripe.create_refund", args, "a"))
    same = approval_key(
        "stripe.create_refund",
        effect_hash("stripe.create_refund", dict(reversed(args.items())), "a"),
    )
    other_key = approval_key("stripe.create_refund", effect_hash("stripe.create_refund", args, "b"))
    other_args = approval_key(
        "stripe.create_refund",
        effect_hash("stripe.create_refund", {**args, "amount_cents": 101}, "a"),
    )
    assert k1 == same and k1 != other_key and k1 != other_args


def test_helpers() -> None:
    assert redact_args({"email": "x@y.z", "api_key": "sk", "card_number": 4242, "n": 1}) == {
        "email": "x***@y.z",
        "api_key": "***",
        "card_number": "***",
        "n": 1,
    }
    title = render_title(
        "Change {args.product_id} to {facts.new_cents_usd} ({facts.pct}%)",
        "t",
        {"product_id": "prod_1"},
        {"new_cents": 1999, "pct": -5.5},
    )
    assert title == "Change prod_1 to $19.99 (-5.5%)"
    assert render_title(None, "a.b", {}, {}) == "Approve a.b"
    assert len(render_title("{args.x}", "t", {"x": "y" * 500}, {})) == 120


# --- 7. cancellation after the status cache expires --------------------------------------


def test_cancel_takes_effect_after_cache_expiry() -> None:
    h = BrokerHarness(status_cache_s=0.5)
    try:
        r = Run(h)
        r.handshake()
        assert r.tool("helpdesk.list_tickets", {}).status_code == 200
        r.fake.state, r.fake.cancel_requested = "cancelling", True
        time.sleep(0.6)
        err(r.tool("helpdesk.list_tickets", {}), 409, "RUN_CANCELLED")
        # events and result are still accepted while cancelling
        ev = {
            "client_event_id": "e1",
            "type": "log",
            "occurred_at": "2026-12-03T00:00:00Z",
            "payload": {"level": "info", "message": "bye"},
        }
        assert r.post("/sdk/v1/events", {"events": [ev]}).json()["accepted"] == 1
        res = r.post(
            "/sdk/v1/result",
            {
                "status": "failed",
                "error": {"code": "RUN_CANCELLED", "message": "x", "retryable": False},
            },
        )
        assert res.status_code == 200 and r.fake.state == "cancelled"
    finally:
        h.close()


# --- LLM usage -------------------------------------------------------------------------


def test_chat_reports_usage(run: Run) -> None:
    r = run.post(
        "/sdk/v1/llm/chat", {"profile": "mock", "messages": [{"role": "user", "content": "hi"}]}
    )
    assert r.status_code == 200, r.text
    (usage,) = run.fake.usage
    assert usage["profile"] == "mock" and usage["attempt"] == 1
    assert usage["input_tokens"] == r.json()["usage"]["input_tokens"]


def test_llm_profile_override(h: BrokerHarness) -> None:
    r = Run(h, caps=("llm:fast",))
    r.token = h.mint(r.fake, ("llm:fast",), llm_profile_override="mock")
    r.http.headers["Authorization"] = f"Bearer {r.token}"
    r.handshake()
    out = r.post(
        "/sdk/v1/llm/chat", {"profile": "fast", "messages": [{"role": "user", "content": "hi"}]}
    )
    assert out.status_code == 200, out.text
    assert r.fake.usage[-1]["profile"] == "mock"


def test_structured_output_invalid_still_reports_usage() -> None:
    gw = FastAPI()

    @gw.post("/internal/v1/chat")
    async def chat() -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "STRUCTURED_OUTPUT_INVALID",
                    "message": "bad",
                    "request_id": "x",
                    "details": {
                        "raw": "{}",
                        "validation_errors": ["x"],
                        "cost_micros": 12,
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                        "model": "m",
                        "provider": "p",
                    },
                }
            },
        )

    h = BrokerHarness(apps={"llm-gateway": gw})
    try:
        r = Run(h)
        r.handshake()
        out = r.post(
            "/sdk/v1/llm/chat",
            {
                "profile": "mock",
                "response_schema": {"type": "object"},
                "messages": [{"role": "user", "content": "hi"}],
            },
        )
        err(out, 422, "STRUCTURED_OUTPUT_INVALID")
        (usage,) = r.fake.usage
        assert (usage["input_tokens"], usage["output_tokens"], usage["cost_micros"]) == (10, 5, 12)
        assert (usage["provider"], usage["model"]) == ("p", "m")
    finally:
        h.close()


def test_unreachable_upstream_is_502() -> None:
    h = BrokerHarness()
    try:
        r = Run(h)
        r.handshake()
        del h.transport._t["llm-gateway"]
        out = r.post(
            "/sdk/v1/llm/chat", {"profile": "mock", "messages": [{"role": "user", "content": "hi"}]}
        )
        err(out, 502, "UPSTREAM_ERROR")
    finally:
        h.close()


def test_internal_token_constant_matches() -> None:
    assert TOKEN and RUN_TOKEN_KEY


# --- P2-SP-01: decision flow --------------------------------------------------------------


def test_approval_reporting_sequence_pending_then_approved_ok(h: BrokerHarness) -> None:
    r = Run(h, policy=ALWAYS_REFUND)
    r.handshake()
    rid = err(_refund(r, "refund-1"), 409, "APPROVAL_PENDING")["details"]["input_request_id"]
    h.control.request_by_id(r.fake, rid).update(state="answered", answer={"choice": "approve"})
    assert _refund(r, "refund-1").status_code == 200
    assert [(tc["decision"], tc["status"]) for tc in r.calls()] == [
        ("pending", "not_executed"),
        ("approved", "ok"),
    ]


def test_deny_wins_on_reevaluation_after_approval(h: BrokerHarness) -> None:
    r = Run(h, policy=ALWAYS_REFUND)
    r.handshake()
    rid = err(_refund(r, "refund-1"), 409, "APPROVAL_PENDING")["details"]["input_request_id"]
    h.control.request_by_id(r.fake, rid).update(state="answered", answer={"choice": "approve"})
    r.fake.policy = {**ALWAYS_REFUND, "blocked_tools": ["stripe.create_refund"]}
    e = err(_refund(r, "refund-1"), 403, "POLICY_DENIED")
    assert e["details"]["reason_code"] == "TOOL_BLOCKED"
    assert [tc["decision"] for tc in r.calls()] == ["pending", "deny"]
    assert r.h.workspace_state(r.fake.workspace_id or "")["refunds"] == []


def test_rejected_approval_is_reported(h: BrokerHarness) -> None:
    r = Run(h, policy=ALWAYS_REFUND)
    r.handshake()
    rid = err(_refund(r, "refund-1"), 409, "APPROVAL_PENDING")["details"]["input_request_id"]
    h.control.request_by_id(r.fake, rid).update(state="answered", answer={"choice": "reject"})
    err(_refund(r, "refund-1"), 409, "ACTION_REJECTED")
    assert [tc["decision"] for tc in r.calls()] == ["pending", "rejected"]
    rid2 = h.control.request_by_id(r.fake, rid)
    rid2["state"] = "expired"
    err(_refund(r, "refund-1"), 409, "APPROVAL_EXPIRED")


def test_policy_deny_is_recorded_by_control(h: BrokerHarness) -> None:
    r = Run(h, policy={"spend_cap_cents_per_day": 100})
    r.handshake()
    e = err(_refund(r, "refund-1"), 403, "POLICY_DENIED")
    assert e["details"]["reason_code"] == "SPEND_CAP_EXCEEDED"
    (tc,) = r.calls()
    assert (tc["decision"], tc["status"], tc["amount_cents"]) == ("deny", "not_executed", 2900)


def test_invoice_facts_come_from_the_sandbox(h: BrokerHarness) -> None:
    # 05 §6.3: draft amount = subtotal + tax computed from pending items; finalize amount comes
    # from `stripe._get_invoice`, an internal demo-saas tool.
    caps = (
        "tool:stripe.list_pending_invoice_items",
        "tool:stripe.create_draft_invoice",
        "tool:stripe.finalize_invoice",
    )
    r = Run(h, caps)
    r.handshake()
    items = r.tool("stripe.list_pending_invoice_items", {}).json()["result"]["items"]
    cid = items[0]["customer_id"]
    subtotal = sum(i["amount_cents"] for i in items if i["customer_id"] == cid)
    draft = r.tool("stripe.create_draft_invoice", {"customer_id": cid, "tax_rate_bps": 1000}, "d")
    assert draft.status_code == 200, draft.text
    total = draft.json()["result"]["total_cents"]
    assert total == subtotal + (subtotal * 1000 + 5000) // 10000
    fin = r.tool(
        "stripe.finalize_invoice", {"invoice_id": draft.json()["result"]["invoice_id"]}, "f"
    )
    err(fin, 409, "APPROVAL_PENDING")  # the default policy asks before finalising
    calls = {tc["tool"]: tc for tc in r.calls()}
    assert calls["stripe.create_draft_invoice"]["facts"] == {"total_cents": total}
    fin_call = calls["stripe.finalize_invoice"]
    assert (fin_call["facts"], fin_call["decision"]) == ({"total_cents": total}, "pending")


# --- P2-SP-05: rate limit -------------------------------------------------------------------


def test_token_bucket_refills() -> None:
    from am_broker.ratelimit import TokenBuckets

    now = [0.0]
    b = TokenBuckets(50, clock=lambda: now[0])
    assert all(b.take("t") == 0 for _ in range(50))
    wait = b.take("t")
    assert wait == pytest.approx(1 / 50)
    assert b.take("other") == 0  # per token
    now[0] += 0.1  # 5 tokens back
    assert all(b.take("t") == 0 for _ in range(5))
    assert b.take("t") > 0
    now[0] += 10
    assert all(b.take("t") == 0 for _ in range(50))  # capped at capacity


def test_rate_limit_is_per_run_token(h: BrokerHarness) -> None:
    r1, r2 = Run(h), Run(h)
    r1.handshake()
    codes = [r1.post("/sdk/v1/heartbeat", {}).status_code for _ in range(80)]
    assert codes.count(429) >= 20 and set(codes) <= {200, 429}
    limited = next(
        resp
        for resp in (r1.post("/sdk/v1/heartbeat", {}) for _ in range(5))
        if resp.status_code == 429
    )
    e = err(limited, 429, "RATE_LIMITED")
    assert e["details"] == {"limit_per_s": 50.0}
    assert limited.headers["Retry-After"] == "1"
    r2.handshake()  # another token is unaffected
    assert r2.post("/sdk/v1/heartbeat", {}).status_code == 200
    assert h.server.url and h.internal.get("/healthz").status_code == 200
