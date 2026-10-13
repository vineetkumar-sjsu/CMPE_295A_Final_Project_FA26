"""Phase 2 conformance: policy, approvals (05 §4, §7), connections and knowledge (05 §3.6)."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx

from agentmkt_testkit.conformance.conftest import Sdk
from agentmkt_testkit.conformance.target import ConformanceTarget
from agentmkt_testkit.conformance.test_sdk_api import assert_error

REPLY_CAPS = ("tool:helpdesk.list_tickets", "tool:helpdesk.reply_ticket")
ALWAYS_REPLY = {"approval_rules": [{"tool": "helpdesk.reply_ticket", "always": True}]}


def _first_open_ticket(sdk: Sdk) -> str:
    r = sdk.post("/sdk/v1/tools/helpdesk.list_tickets", {"args": {"limit": 1}})
    assert r.status_code == 200, r.text
    ticket_id: str = r.json()["result"]["tickets"][0]["id"]
    return ticket_id


def _reply(sdk: Sdk, ticket_id: str, key: str) -> httpx.Response:
    return sdk.post(
        "/sdk/v1/tools/helpdesk.reply_ticket",
        {
            "args": {"ticket_id": ticket_id, "body": "Thanks!", "new_status": "pending"},
            "idempotency_key": key,
        },
    )


def _pending(r: httpx.Response) -> str:
    err = assert_error(r, 409, "APPROVAL_PENDING")
    request_id: str = err["details"]["input_request_id"]
    assert request_id
    return request_id


# --- approvals (05 §4) -------------------------------------------------------------------


def test_approval_pending_then_approved_executes_once(
    new_sdk: Callable[..., Sdk], target: ConformanceTarget
) -> None:
    sdk = new_sdk(REPLY_CAPS, policy=ALWAYS_REPLY)  # no input:ask: policy approvals still readable
    ticket = _first_open_ticket(sdk)
    request_id = _pending(_reply(sdk, ticket, "reply-1"))
    assert _pending(_reply(sdk, ticket, "reply-1")) == request_id  # same effect, same request
    polled = sdk.get(f"/sdk/v1/human/requests/{request_id}", params={"wait": 0})
    assert polled.status_code == 200 and polled.json()["state"] == "open"
    target.answer(sdk.run, request_id, {"choice": "approve"})
    done = _reply(sdk, ticket, "reply-1")
    assert done.status_code == 200, done.text
    assert done.json()["tool_call_id"]
    again = _reply(sdk, ticket, "reply-1")
    assert again.status_code == 200 and again.json()["result"] == done.json()["result"]


def test_one_approval_authorises_exactly_one_effect(
    new_sdk: Callable[..., Sdk], target: ConformanceTarget
) -> None:
    sdk = new_sdk(REPLY_CAPS, policy=ALWAYS_REPLY)
    ticket = _first_open_ticket(sdk)
    first = _pending(_reply(sdk, ticket, "reply-1"))
    target.answer(sdk.run, first, {"choice": "approve"})
    assert _reply(sdk, ticket, "reply-1").status_code == 200
    second = _pending(_reply(sdk, ticket, "reply-2"))  # new idempotency key = new effect
    assert second != first


def test_approval_rejected(new_sdk: Callable[..., Sdk], target: ConformanceTarget) -> None:
    sdk = new_sdk(REPLY_CAPS, policy=ALWAYS_REPLY)
    ticket = _first_open_ticket(sdk)
    request_id = _pending(_reply(sdk, ticket, "reply-1"))
    target.answer(sdk.run, request_id, {"choice": "reject"})
    assert_error(_reply(sdk, ticket, "reply-1"), 409, "ACTION_REJECTED")


def test_approval_expired(new_sdk: Callable[..., Sdk], target: ConformanceTarget) -> None:
    sdk = new_sdk(REPLY_CAPS, policy=ALWAYS_REPLY)
    ticket = _first_open_ticket(sdk)
    request_id = _pending(_reply(sdk, ticket, "reply-1"))
    target.expire(sdk.run, request_id)
    assert sdk.get(f"/sdk/v1/human/requests/{request_id}").json()["state"] == "expired"
    assert_error(_reply(sdk, ticket, "reply-1"), 409, "APPROVAL_EXPIRED")


# --- policy denials (05 §7.3) -------------------------------------------------------------------


def _denied(r: httpx.Response, reason: str) -> None:
    err = assert_error(r, 403, "POLICY_DENIED")
    assert err["details"]["reason_code"] == reason


def test_blocked_tool(new_sdk: Callable[..., Sdk]) -> None:
    sdk = new_sdk(REPLY_CAPS, policy={"blocked_tools": ["helpdesk.reply_ticket"]})
    _denied(_reply(sdk, _first_open_ticket(sdk), "reply-1"), "TOOL_BLOCKED")


def test_daily_action_limit(new_sdk: Callable[..., Sdk]) -> None:
    sdk = new_sdk(REPLY_CAPS, policy={"max_side_effects_per_day": 1})
    ticket = _first_open_ticket(sdk)
    assert _reply(sdk, ticket, "reply-1").status_code == 200
    _denied(_reply(sdk, ticket, "reply-2"), "DAILY_ACTION_LIMIT")


def test_spend_cap(new_sdk: Callable[..., Sdk]) -> None:
    sdk = new_sdk(("tool:stripe.create_refund",), policy={"spend_cap_cents_per_day": 1000})
    r = sdk.post(
        "/sdk/v1/tools/stripe.create_refund",
        {
            "args": {
                "charge_id": "ch_conformance",
                "amount_cents": 2900,
                "reason": "requested_by_customer",
            },
            "idempotency_key": "refund-1",
        },
    )
    _denied(r, "SPEND_CAP_EXCEEDED")


def test_outside_working_hours(new_sdk: Callable[..., Sdk]) -> None:
    today = datetime.now(UTC).isoweekday()
    days = [d for d in range(1, 8) if d != today]
    policy = {"timezone": "UTC", "working_hours": {"days": days, "start": "00:00", "end": "23:59"}}
    sdk = new_sdk(REPLY_CAPS, policy=policy)
    _denied(_reply(sdk, _first_open_ticket(sdk), "reply-1"), "OUTSIDE_WORKING_HOURS")


def test_read_only_tools_ignore_side_effect_rules(new_sdk: Callable[..., Sdk]) -> None:
    policy = {
        "max_side_effects_per_day": 0,
        "approval_rules": [{"tool": "helpdesk.reply_ticket", "always": True}],
    }
    sdk = new_sdk(REPLY_CAPS, policy=policy)
    assert sdk.post("/sdk/v1/tools/helpdesk.list_tickets", {"args": {}}).status_code == 200


# --- connections (05 §3.3 step 6) ----------------------------------------------------------------


def test_needs_connection_in_configurable_mode(new_sdk: Callable[..., Sdk]) -> None:
    caps = ("tool:stripe.find_customer", "tool:helpdesk.list_tickets")
    sdk = new_sdk(caps, mode="configurable", connections=[])
    r = sdk.post("/sdk/v1/tools/stripe.find_customer", {"args": {"email": "ann@example.com"}})
    assert_error(r, 409, "NEEDS_CONNECTION")
    # connectors without a live back end keep using the sandbox
    assert sdk.post("/sdk/v1/tools/helpdesk.list_tickets", {"args": {}}).status_code == 200


# --- knowledge (05 §3.6) ---

DOCS = [
    {
        "filename": "password-reset.md",
        "content": (
            "# Password reset\n\nOpen Settings, choose Security and click Reset password. "
            "A reset link arrives by email."
        ),
    },
    {
        "filename": "api-limits.md",
        "content": "# API limits\n\nThe API allows 100 requests per minute per key.",
    },
]


def test_knowledge_needs_capability(new_sdk: Callable[..., Sdk]) -> None:
    sdk = new_sdk(("input:ask",), documents=DOCS)
    assert_error(
        sdk.post("/sdk/v1/knowledge/search", {"query": "reset password"}), 403, "CAPABILITY_DENIED"
    )


def test_knowledge_search(new_sdk: Callable[..., Sdk]) -> None:
    sdk = new_sdk(("knowledge:search",), documents=DOCS)
    r = sdk.post("/sdk/v1/knowledge/search", {"query": "how do I reset my password", "top_k": 1})
    assert r.status_code == 200, r.text
    passages: list[dict[str, Any]] = r.json()["passages"]
    assert len(passages) == 1
    assert {"ref", "document_name", "text", "score"} <= set(passages[0])
    assert passages[0]["document_name"] == "password-reset.md"
    assert_error(sdk.post("/sdk/v1/knowledge/search", {"query": ""}), 422, "VALIDATION_ERROR")
