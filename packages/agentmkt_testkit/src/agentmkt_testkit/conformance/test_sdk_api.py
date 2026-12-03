"""The `/sdk/v1` contract (docs/plan/05 §3), checked over HTTP against the target broker."""

import time
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from jsonschema import Draft202012Validator

from agentmkt_testkit.conformance.conftest import CAPS, Sdk
from agentmkt_testkit.conformance.target import ConformanceTarget


def assert_error(r: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert r.status_code == status, r.text
    err: dict[str, Any] = r.json()["error"]
    assert err["code"] == code
    assert {"code", "message", "details", "request_id"} <= set(err)
    return err


# --- auth (05 §2) ----------------------------------------------------------------


def test_missing_and_wrong_token_are_unauthenticated(sdk: Sdk) -> None:
    r = httpx.post(f"{sdk.run.base_url}/sdk/v1/heartbeat", json={})
    assert_error(r, 401, "UNAUTHENTICATED")
    r = httpx.post(
        f"{sdk.run.base_url}/sdk/v1/heartbeat", json={}, headers={"Authorization": "Bearer nope"}
    )
    assert_error(r, 401, "UNAUTHENTICATED")


# --- lifecycle (05 §3.1) ------------------------------------------------------------


def test_handshake_response_shape(new_sdk: Callable[..., Sdk]) -> None:
    sdk = new_sdk(handshake=False, input={"behaviour": "ok"}, config={"message": "hi"})
    hs = sdk.handshake()
    run = hs["run"]
    for key in (
        "id",
        "attempt",
        "trigger",
        "installation_id",
        "agent_slug",
        "agent_version",
        "created_at",
    ):
        assert key in run
    assert run["id"] == sdk.run.run_id and run["agent_slug"] == sdk.run.agent_slug
    assert run.get("input") == {"behaviour": "ok"}
    assert hs["config"] == {"message": "hi"}
    assert hs["mode"] in ("ready_to_use", "configurable")
    assert sorted(hs["capabilities"]) == sorted(CAPS)
    assert {"active_timeout_s", "max_input_wait_s", "active_seconds_used"} <= set(hs["limits"])
    assert isinstance(hs["heartbeat_interval_s"], int) and "server_time" in hs


def test_handshake_with_wrong_slug_is_forbidden(new_sdk: Callable[..., Sdk]) -> None:
    sdk = new_sdk(handshake=False)
    r = sdk.post(
        "/sdk/v1/handshake", {"protocol": "v1", "sdk_version": "x", "agent_slug": "someone-else"}
    )
    assert_error(r, 403, "FORBIDDEN")


def test_heartbeat(sdk: Sdk) -> None:
    r = sdk.post("/sdk/v1/heartbeat", {})
    assert r.status_code == 200 and r.json()["cancel_requested"] is False


def test_cancel_is_reported_by_heartbeat_and_blocks_other_calls(
    sdk: Sdk, target: ConformanceTarget
) -> None:
    target.cancel(sdk.run)
    assert sdk.post("/sdk/v1/heartbeat", {}).json()["cancel_requested"] is True
    assert_error(
        sdk.post("/sdk/v1/tools/helpdesk.list_tickets", {"args": {}}), 409, "RUN_CANCELLED"
    )
    r = sdk.post(
        "/sdk/v1/result",
        {
            "status": "failed",
            "error": {"code": "RUN_CANCELLED", "message": "x", "retryable": False},
        },
    )
    assert r.status_code == 200  # result is allowed while cancelling


def _event(cid: str, type_: str = "log", **payload: Any) -> dict[str, Any]:
    return {
        "client_event_id": cid,
        "type": type_,
        "occurred_at": "2026-12-01T17:03:00Z",
        "payload": payload or {"level": "info", "message": "hello", "fields": {}},
    }


def test_events_accept_agent_types_and_reject_platform_types(sdk: Sdk) -> None:
    r = sdk.post(
        "/sdk/v1/events",
        {
            "events": [
                _event("e1"),
                _event("e2", "progress", percent=10, message="x"),
                _event("e3", "metric", name="n", value=1, unit=None),
                _event("e4", "artifact", name="a.md", media_type="text/markdown", content="#"),
                _event("e5", "state_changed", to="running"),
            ]
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["accepted"] == 4
    assert [(x["client_event_id"], x["code"]) for x in body["rejected"]] == [
        ("e5", "EVENT_TYPE_NOT_ALLOWED")
    ]


@pytest.mark.parametrize("count", [0, 201])
def test_events_batch_bounds(sdk: Sdk, count: int) -> None:
    r = sdk.post("/sdk/v1/events", {"events": [_event(f"e{i}") for i in range(count)]})
    assert_error(r, 422, "VALIDATION_ERROR")


def test_result_is_recorded(sdk: Sdk) -> None:
    r = sdk.post("/sdk/v1/result", {"status": "succeeded", "result": {"ok": True}})
    assert r.status_code == 200 and r.json()["recorded"] is True


# --- llm (05 §3.2) ---------------------------------------------------------------------


def test_chat_needs_the_profile_capability(new_sdk: Callable[..., Sdk]) -> None:
    sdk = new_sdk(["input:ask"])
    r = sdk.post(
        "/sdk/v1/llm/chat", {"profile": "fast", "messages": [{"role": "user", "content": "hi"}]}
    )
    assert_error(r, 403, "CAPABILITY_DENIED")


def test_chat_unknown_profile(sdk: Sdk) -> None:
    r = sdk.post(
        "/sdk/v1/llm/chat", {"profile": "gpt-9", "messages": [{"role": "user", "content": "hi"}]}
    )
    assert_error(r, 400, "UNKNOWN_PROFILE")


def test_chat_with_mock_and_schema(sdk: Sdk) -> None:
    schema = {
        "title": "Answer",
        "type": "object",
        "required": ["answer"],
        "properties": {"answer": {"type": "string", "minLength": 3}},
    }
    r = sdk.post(
        "/sdk/v1/llm/chat",
        {
            "profile": "mock",
            "messages": [{"role": "user", "content": "hi"}],
            "response_schema": schema,
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert {"content", "parsed", "model", "usage", "cost_micros"} <= set(body)
    assert {"input_tokens", "output_tokens"} <= set(body["usage"])
    assert list(Draft202012Validator(schema).iter_errors(body["parsed"])) == []


# --- tools (05 §3.3) ------------------------------------------------------------------------


def test_unknown_tool(sdk: Sdk) -> None:
    assert_error(sdk.post("/sdk/v1/tools/helpdesk.delete_all", {"args": {}}), 404, "UNKNOWN_TOOL")


def test_tool_without_capability(sdk: Sdk) -> None:
    r = sdk.post(
        "/sdk/v1/tools/helpdesk.escalate_ticket",
        {"args": {"ticket_id": "t-1001", "note": "x"}, "idempotency_key": "k1"},
    )
    assert_error(r, 403, "CAPABILITY_DENIED")


def test_tool_with_invalid_args(sdk: Sdk) -> None:
    r = sdk.post("/sdk/v1/tools/helpdesk.list_tickets", {"args": {"limit": 1000}})
    assert_error(r, 422, "VALIDATION_ERROR")


def test_side_effect_tool_needs_idempotency_key(sdk: Sdk) -> None:
    r = sdk.post(
        "/sdk/v1/tools/helpdesk.reply_ticket",
        {"args": {"ticket_id": "t-1001", "body": "hi", "new_status": "pending"}},
    )
    assert_error(r, 422, "IDEMPOTENCY_KEY_REQUIRED")


def test_read_tool_and_side_effect_tool(sdk: Sdk) -> None:
    r = sdk.post("/sdk/v1/tools/helpdesk.list_tickets", {"args": {"status": "open", "limit": 2}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["result"]["tickets"]) == 2 and body["tool_call_id"]
    ticket_id = body["result"]["tickets"][0]["id"]
    reply = {
        "args": {"ticket_id": ticket_id, "body": "Thanks!", "new_status": "pending"},
        "idempotency_key": "reply-1",
    }
    first = sdk.post("/sdk/v1/tools/helpdesk.reply_ticket", reply)
    second = sdk.post("/sdk/v1/tools/helpdesk.reply_ticket", reply)
    assert first.status_code == second.status_code == 200, first.text
    assert first.json()["result"] == second.json()["result"]  # idempotent by key


def test_backend_error_is_tool_error(sdk: Sdk) -> None:
    r = sdk.post("/sdk/v1/tools/helpdesk.get_ticket", {"args": {"ticket_id": "t-0000"}})
    assert r.status_code in (404, 422)
    err = assert_error(r, r.status_code, "TOOL_ERROR")
    assert err["details"]["tool_code"] == "NOT_FOUND"


def test_list_tools_is_restricted_to_capabilities(sdk: Sdk) -> None:
    r = sdk.get("/sdk/v1/tools")
    assert r.status_code == 200
    names = sorted(t["name"] for t in r.json()["items"])
    assert names == ["helpdesk.get_ticket", "helpdesk.list_tickets", "helpdesk.reply_ticket"]
    for t in r.json()["items"]:
        assert {"name", "description", "input_schema", "side_effect"} <= set(t)


# --- human (05 §3.4) ---------------------------------------------------------------------------

CHOICES = {
    "type": "object",
    "x-ui": "choices",
    "required": ["choice"],
    "additionalProperties": False,
    "properties": {"choice": {"type": "string", "enum": ["approve", "reject"]}},
}


def _ask(sdk: Sdk, key: str = "replies:abc123") -> httpx.Response:
    return sdk.post(
        "/sdk/v1/human/requests",
        {
            "key": key,
            "title": "Send?",
            "prompt": "Send replies?",
            "schema": CHOICES,
            "timeout_s": 600,
        },
    )


def test_human_needs_input_capability(new_sdk: Callable[..., Sdk]) -> None:
    assert_error(_ask(new_sdk(["llm:mock"])), 403, "CAPABILITY_DENIED")


def test_human_policy_prefix_is_reserved(sdk: Sdk) -> None:
    assert_error(_ask(sdk, "policy:stripe.create_refund:abc"), 422, "VALIDATION_ERROR")


def test_human_request_create_wait_and_answer(sdk: Sdk, target: ConformanceTarget) -> None:
    created = _ask(sdk)
    assert created.status_code == 200, created.text
    req = created.json()
    assert req["state"] == "open" and req["id"] and req["deadline_at"]
    again = _ask(sdk).json()
    assert again["id"] == req["id"]  # idempotent by (run, key)
    started = time.monotonic()
    polled = sdk.get(f"/sdk/v1/human/requests/{req['id']}", params={"wait": 1}).json()
    assert polled["state"] == "open" and time.monotonic() - started >= 0.9
    target.answer(sdk.run, req["id"], {"choice": "approve"})
    answered = sdk.get(f"/sdk/v1/human/requests/{req['id']}", params={"wait": 5}).json()
    assert answered["state"] == "answered" and answered["answer"] == {"choice": "approve"}


# --- actions (05 §3.5) ---


def test_actions_claim_and_complete(sdk: Sdk) -> None:
    a = {"X-Claim-Token": "token-a"}
    b = {"X-Claim-Token": "token-b"}
    assert (
        sdk.post("/sdk/v1/actions/claim", {"key": "reply:t-1"}, headers=a).json()["status"]
        == "claimed"
    )
    assert (
        sdk.post("/sdk/v1/actions/claim", {"key": "reply:t-1"}, headers=a).json()["status"]
        == "claimed"
    )
    assert (
        sdk.post("/sdk/v1/actions/claim", {"key": "reply:t-1"}, headers=b).json()["status"]
        == "in_doubt"
    )
    r = sdk.post("/sdk/v1/actions/complete", {"key": "reply:t-1", "result": {"id": 7}}, headers=a)
    assert r.status_code == 200 and r.json()["status"] == "completed"
    done = sdk.post("/sdk/v1/actions/claim", {"key": "reply:t-1"}, headers=b).json()
    assert done == {"status": "completed", "result": {"id": 7}}


def test_actions_complete_with_other_token_needs_force(sdk: Sdk) -> None:
    sdk.post("/sdk/v1/actions/claim", {"key": "k"}, headers={"X-Claim-Token": "a"})
    r = sdk.post(
        "/sdk/v1/actions/complete", {"key": "k", "result": 1}, headers={"X-Claim-Token": "b"}
    )
    assert_error(r, 409, "CONFLICT")
    r = sdk.post(
        "/sdk/v1/actions/complete",
        {"key": "k", "result": 1, "force": True},
        headers={"X-Claim-Token": "b"},
    )
    assert r.status_code == 200
