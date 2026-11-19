"""Phase 2 (P2-VK-01..07): connections, backends, policy, pause/upgrade, schedules, webhooks,
knowledge, usage/audit/retention. Broker / demo-saas / llm-gateway mocked with respx."""

import base64
import hashlib
import hmac
import itertools
import json
import logging
import math
import random
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from am_control.db import models as m
from am_control.routes.phase2 import next_fire, validate_cron
from am_control.services.core import utcnow
from am_control.services.knowledge import chunk_text
from am_control.work.maintenance import run_maintenance
from am_control.work.scheduler import fire_due
from sqlalchemy import select, text, update

REFUND_CAPS = [
    "input:ask",
    "llm:mock",
    "tool:helpdesk.list_tickets",
    "tool:helpdesk.reply_ticket",
    "tool:stripe.create_refund",
]


def mock_embed(texts: list[str]) -> list[list[float]]:
    """Bag-of-words hashing like the gateway's mock (06 §2.7)."""
    out = []
    for t in texts:
        acc = [0.0] * 384
        for word in re.findall(r"[a-z0-9]+", t.lower()) or ["empty"]:
            rng = random.Random(int(hashlib.sha256(word.encode()).hexdigest(), 16))
            for i in range(384):
                acc[i] += rng.gauss(0, 1)
        norm = math.sqrt(sum(x * x for x in acc)) or 1.0
        out.append([x / norm for x in acc])
    return out


def install_embed_mock(h: Any) -> None:
    def embed(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["texts"]
        return httpx.Response(200, json={"vectors": mock_embed(texts), "model": "mock"})

    h.mock.post("http://llm-gateway:8300/internal/v1/embed").mock(side_effect=embed)


async def publish_internal(h: Any, manifest: dict[str, Any]) -> None:
    """Admin-published internal versions skip certification, so P2 tests can install them."""
    admin = await h.token(
        h.ctx.settings.bootstrap_admin_email, h.ctx.settings.bootstrap_admin_password
    )
    await h.publish(admin, h.make_bundle({**manifest, "internal": True}))


def refund_manifest(h: Any, **kw: Any) -> dict[str, Any]:
    base = {
        "slug": "refunder",
        "permissions": {
            "llm_profiles": ["mock"],
            "input": True,
            "tools": ["helpdesk.list_tickets", "helpdesk.reply_ticket", "stripe.create_refund"],
        },
        "triggers": ["manual", "schedule", "webhook"],
        "default_policy": {
            "approval_rules": [
                {"tool": "stripe.create_refund", "fact": "amount_cents", "op": "gt", "value": 5000}
            ],
            "spend_cap_cents_per_day": 50000,
        },
    }
    return h.echo_manifest(**{**base, **kw})


@pytest.fixture
async def p2(h, ctx):  # type: ignore[no-untyped-def]
    ctx.settings.platform_phase = 2
    h.mock_demo_saas()
    await publish_internal(h, refund_manifest(h))
    return h


async def _install(h: Any, buyer: Any, mode: str = "ready_to_use", **kw: Any) -> dict[str, Any]:
    return await h.install(buyer, "refunder", mode=mode, caps=REFUND_CAPS, **kw)  # type: ignore[no-any-return]


# ---------------------------------------------------------------- connections & backends


def mock_secrets(h: Any) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []

    def secrets_(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        key = body["plaintext"]["api_key"]
        if key.startswith(("sk_live_", "rk_live_")):
            return httpx.Response(
                422,
                json={
                    "error": {"code": "LIVE_KEY_NOT_ALLOWED", "message": "live keys are rejected"}
                },
            )
        if "bad" in key:
            return httpx.Response(
                200,
                json={
                    "ciphertext_b64": "",
                    "key_version": 1,
                    "verified": False,
                    "error_code": "CREDENTIAL_INVALID",
                },
            )
        ct = base64.b64encode(b"\x00" * 12 + b"opaque" + b"\x01" * 16).decode()
        return httpx.Response(
            200, json={"ciphertext_b64": ct, "key_version": 1, "verified": True, "error_code": None}
        )

    h.mock.post("http://broker:8101/internal/v1/secrets").mock(side_effect=secrets_)
    return seen


async def test_connections_and_backends(p2, ctx, caplog) -> None:  # type: ignore[no-untyped-def]
    h = p2
    seen = mock_secrets(h)
    buyer = await h.signup("b@example.com")
    c, csrf = buyer
    inst = await _install(h, buyer, mode="configurable")
    assert inst["readiness"] == {"ready": False, "missing": ["connection:stripe"]}
    r = await c.post(f"/api/v1/installations/{inst['id']}/runs", headers=csrf, json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "NEEDS_CONNECTION"
    backend = await h.client.get(
        f"/internal/v1/installations/{inst['id']}/backends/stripe", headers=h.INTERNAL
    )
    assert backend.status_code == 409 and backend.json()["error"]["code"] == "NEEDS_CONNECTION"
    live = await c.post(
        "/api/v1/connections",
        headers=csrf,
        json={"connector": "stripe", "label": "Main", "api_key": "sk_live_abcdefghijklmnop"},
    )
    assert live.status_code == 422 and live.json()["error"]["code"] == "LIVE_KEY_NOT_ALLOWED"
    bad = await c.post(
        "/api/v1/connections",
        headers=csrf,
        json={"connector": "stripe", "label": "Main", "api_key": "rk_test_badbadbadbad"},
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "CREDENTIAL_INVALID"
    secret_key = "rk_test_SUPERSECRET123456789"
    caplog.set_level(logging.DEBUG)
    ok = await c.post(
        "/api/v1/connections",
        headers=csrf,
        json={"connector": "stripe", "label": "Main", "api_key": secret_key},
    )
    assert ok.status_code == 201
    conn = ok.json()
    assert conn["key_hint"] == "rk_test_…6789" and conn["status"] == "active"
    assert seen[-1]["verify"] is True and seen[-1]["tenant_id"]
    again = await c.post(
        "/api/v1/connections",
        headers=csrf,
        json={"connector": "stripe", "label": "New", "api_key": secret_key + "X"},
    )
    items = {i["id"]: i["status"] for i in (await c.get("/api/v1/connections")).json()["items"]}
    assert items == {conn["id"]: "revoked", again.json()["id"]: "active"}
    # plaintext never touches the DB or the logs
    async with ctx.sessionmaker() as s:
        dump = json.dumps(
            [
                list(r)
                for r in (
                    await s.execute(
                        text("SELECT encode(ciphertext,'escape'), connector FROM secrets")
                    )
                ).all()
            ]
        )
        dump += json.dumps(
            [list(map(str, r)) for r in (await s.execute(text("SELECT * FROM connections"))).all()]
        )
        dump += json.dumps(
            [str(r) for r in (await s.execute(text("SELECT details FROM audit_events"))).all()]
        )
    assert "SUPERSECRET" not in dump and "SUPERSECRET" not in caplog.text
    inst2 = (await c.get(f"/api/v1/installations/{inst['id']}")).json()
    assert inst2["readiness"] == {"ready": True, "missing": []}
    b = (
        await h.client.get(
            f"/internal/v1/installations/{inst['id']}/backends/stripe", headers=h.INTERNAL
        )
    ).json()
    assert b["backend"] == "live" and b["secret"]["key_version"] == 1
    assert b["secret"]["connector"] == "stripe" and b["secret"]["ciphertext_b64"]
    # ready-to-use installs use the sandbox for stripe
    other = await h.signup("o@example.com")
    rtu = await _install(h, other)
    b2 = (
        await h.client.get(
            f"/internal/v1/installations/{rtu['id']}/backends/stripe", headers=h.INTERNAL
        )
    ).json()
    assert b2 == {"backend": "sandbox", "workspace_id": rtu["sandbox_workspace_id"], "secret": None}
    assert (
        await c.delete(f"/api/v1/connections/{again.json()['id']}", headers=csrf)
    ).status_code == 204


# ---------------------------------------------------------------- policy


async def _running_run(h: Any, buyer: Any, inst: dict[str, Any]) -> str:
    h.mock.post("http://broker:8101/internal/v1/run-tokens").mock(
        return_value=httpx.Response(200, json={"token": "t", "expires_at": "2030-01-01T00:00:00Z"})
    )
    h.mock.post("http://runtime:8200/internal/v1/containers").mock(
        return_value=httpx.Response(201, json={"container_ref": "x", "created": True})
    )
    c, csrf = buyer
    run_id = (
        await c.post(f"/api/v1/installations/{inst['id']}/runs", headers=csrf, json={})
    ).json()["id"]
    await h.run_jobs(["dispatch_run"])
    await h.client.post(
        f"/internal/v1/runs/{run_id}/attempts/1/start",
        headers=h.INTERNAL,
        json={"sdk_version": "1", "protocol": "v1"},
    )
    return str(run_id)


def _eval_body(run_id: str, amount: int, key: str, approved: str | None = None) -> dict[str, Any]:
    args = {"charge_id": "ch_1", "amount_cents": amount, "reason": "requested_by_customer"}
    effect = hashlib.sha256(
        json.dumps({"tool": "stripe.create_refund", "args": args, "idempotency_key": key}).encode()
    ).hexdigest()
    return {
        "run_id": run_id,
        "attempt": 1,
        "tool": "stripe.create_refund",
        "side_effect": True,
        "monetary_fact": "amount_cents",
        "facts": {"amount_cents": amount},
        "args_hash": "h",
        "effect_hash": effect,
        "args_redacted": args,
        "idempotency_key": key,
        "backend": "sandbox",
        "approved_input_request_id": approved,
    }


async def test_policy_default_rules_caps_and_approval(p2) -> None:  # type: ignore[no-untyped-def]
    h = p2
    buyer = await h.signup("b@example.com")
    c, csrf = buyer
    inst = await _install(h, buyer)
    assert inst["policy"]["spend_cap_cents_per_day"] == 50000  # manifest default_policy
    pol = (await c.get(f"/api/v1/installations/{inst['id']}/policy")).json()
    assert (
        "Ask me before stripe.create_refund when amount is greater than $50.00"
        in pol["effective_rules"]
    )
    run_id = await _running_run(h, buyer, inst)

    async def ev(body: dict[str, Any]) -> dict[str, Any]:
        r = await h.client.post("/internal/v1/policy/evaluate", headers=h.INTERNAL, json=body)
        assert r.status_code == 200, r.text
        return dict(r.json())

    small = await ev(_eval_body(run_id, 3000, "refund-t1"))
    assert small["decision"] == "allow" and small["tool_call_id"]
    big_body = _eval_body(run_id, 8000, "refund-t2")
    big = await ev(big_body)
    assert big["decision"] == "require_approval" and big["tool_call_id"] is None
    assert big["rule_index"] == 0 and "greater than $50.00" in big["rule_text"]
    # broker creates the policy approval; buyer approves; broker re-calls with the request id
    key = f"policy:stripe.create_refund:{big_body['effect_hash'][:16]}"
    rid = (
        await h.client.post(
            f"/internal/v1/runs/{run_id}/input-requests",
            headers=h.INTERNAL,
            json={
                "attempt": 1,
                "kind": "policy",
                "key": key,
                "title": "Refund $80.00 on charge ch_1",
                "prompt": "p",
                "schema": {"type": "object"},
                "timeout_s": 600,
            },
        )
    ).json()["id"]
    wrong = await h.client.post(
        "/internal/v1/policy/evaluate",
        headers=h.INTERNAL,
        json={**big_body, "approved_input_request_id": rid},
    )
    assert wrong.status_code == 409  # not answered yet
    await c.post(
        f"/api/v1/input-requests/{rid}/answer", headers=csrf, json={"answer": {"choice": "approve"}}
    )
    approved = await ev({**big_body, "approved_input_request_id": rid})
    assert approved["decision"] == "allow"
    # reserved rows count toward the cap: 3000 + 8000 reserved → 40,000 more exceeds 50,000
    over = await ev(_eval_body(run_id, 40000, "refund-t3"))
    assert over == {
        "decision": "deny",
        "tool_call_id": over["tool_call_id"],
        "reason_code": "SPEND_CAP_EXCEEDED",
        "rule_index": None,
        "rule_text": None,
    }
    spend = (await c.get(f"/api/v1/installations/{inst['id']}/spend-today")).json()
    assert spend["spent_cents"] == 11000 and spend["side_effects_count"] == 2
    assert spend["cap_cents"] == 50000
    async with h.ctx.sessionmaker() as s:
        rows = (
            await s.execute(
                select(m.ToolCall.decision, m.ToolCall.status).order_by(m.ToolCall.created_at)
            )
        ).all()
    assert [tuple(r) for r in rows] == [
        ("allow", "reserved"),
        ("approved", "reserved"),
        ("deny", "not_executed"),
    ]
    # error-finished reservations no longer count
    await h.client.post(
        f"/internal/v1/tool-calls/{approved['tool_call_id']}/finish",
        headers=h.INTERNAL,
        json={"status": "error", "latency_ms": 1},
    )
    assert (await ev(_eval_body(run_id, 4000, "refund-t4")))["decision"] == "allow"
    put = await c.put(
        f"/api/v1/installations/{inst['id']}/policy",
        headers=csrf,
        json={"policy": {"blocked_tools": ["stripe.create_refund"]}},
    )
    assert (
        put.status_code == 200
        and "Never allow stripe.create_refund" in put.json()["effective_rules"]
    )
    assert (await ev(_eval_body(run_id, 1, "refund-t5")))["reason_code"] == "TOOL_BLOCKED"
    bad = await c.put(
        f"/api/v1/installations/{inst['id']}/policy",
        headers=csrf,
        json={
            "policy": {
                "approval_rules": [
                    {"tool": "stripe.create_refund", "fact": "nope", "op": "gt", "value": 1}
                ]
            }
        },
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "POLICY_INVALID"


async def test_concurrent_reservations_respect_cap(p2) -> None:  # type: ignore[no-untyped-def]
    import asyncio

    h = p2
    buyer = await h.signup("b@example.com")
    inst = await _install(h, buyer, policy={"spend_cap_cents_per_day": 3000})
    run_id = await _running_run(h, buyer, inst)
    results = await asyncio.gather(
        *(
            h.client.post(
                "/internal/v1/policy/evaluate",
                headers=h.INTERNAL,
                json=_eval_body(run_id, 1000, f"refund-{i}"),
            )
            for i in range(20)
        )
    )
    decisions = [r.json()["decision"] for r in results]
    assert decisions.count("allow") == 3 and decisions.count("deny") == 17


async def test_pause_resume_and_upgrade(p2) -> None:  # type: ignore[no-untyped-def]
    h = p2
    buyer = await h.signup("b@example.com")
    c, csrf = buyer
    inst = await _install(h, buyer)
    run_id = await _running_run(h, buyer, inst)
    paused = await c.post(f"/api/v1/installations/{inst['id']}/pause", headers=csrf)
    assert paused.json()["enabled"] is False and paused.json()["readiness"]["ready"] is False
    st = (await h.client.get(f"/internal/v1/runs/{run_id}/status", headers=h.INTERNAL)).json()
    assert st["installation_enabled"] is False and st["state"] == "cancelling"
    hb = await h.client.post(
        f"/internal/v1/runs/{run_id}/attempts/1/heartbeat", headers=h.INTERNAL, json={}
    )
    assert hb.json()["cancel_requested"] is True
    b = await h.client.get(
        f"/internal/v1/installations/{inst['id']}/backends/helpdesk", headers=h.INTERNAL
    )
    assert b.status_code == 409 and b.json()["error"]["code"] == "INSTALLATION_DISABLED"
    r = await c.post(f"/api/v1/installations/{inst['id']}/runs", headers=csrf, json={})
    assert r.json()["error"]["code"] == "INSTALLATION_DISABLED"
    assert (await c.post(f"/api/v1/installations/{inst['id']}/resume", headers=csrf)).json()[
        "enabled"
    ] is True
    # upgrade to 0.2.0 that needs one more capability → re-approval required
    await publish_internal(
        h,
        refund_manifest(
            h,
            version="0.2.0",
            permissions={
                "llm_profiles": ["mock"],
                "input": True,
                "tools": [
                    "helpdesk.list_tickets",
                    "helpdesk.reply_ticket",
                    "stripe.create_refund",
                    "stripe.find_customer",
                ],
            },
        ),
    )
    v2 = (await c.get(f"/api/v1/installations/{inst['id']}")).json()["upgrade_available"]
    assert v2["version"] == "0.2.0"
    r = await c.patch(
        f"/api/v1/installations/{inst['id']}", headers=csrf, json={"version_id": v2["version_id"]}
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "PERMISSIONS_NOT_APPROVED"
    assert r.json()["error"]["details"]["missing"] == ["tool:stripe.find_customer"]
    r = await c.patch(
        f"/api/v1/installations/{inst['id']}",
        headers=csrf,
        json={
            "version_id": v2["version_id"],
            "approved_permissions": [*REFUND_CAPS, "tool:stripe.find_customer"],
        },
    )
    assert r.status_code == 200 and r.json()["version"]["version"] == "0.2.0"
    assert r.json()["upgrade_available"] is None
    rollback = await c.patch(
        f"/api/v1/installations/{inst['id']}",
        headers=csrf,
        json={"version_id": inst["version"]["id"], "approved_permissions": REFUND_CAPS},
    )
    assert rollback.json()["version"]["version"] == "0.1.0"


# ---------------------------------------------------------------- schedules & webhooks


def test_cron_validation_and_dst() -> None:
    from am_common.errors import ApiError

    for cron, tz in (
        ("* * * * *", "UTC"),
        ("*/2 * * * *", "UTC"),
        ("0 9 * * *", "Mars/X"),
        ("not a cron", "UTC"),
        ("0 0 * * * *", "UTC"),
    ):
        with pytest.raises(ApiError):
            validate_cron(cron, tz)
    validate_cron("*/5 * * * *", "UTC")
    validate_cron("30 9 * * 1-5", "America/Los_Angeles")
    # DST starts in LA on Mar 14, 2027: 09:00 local is 17:00 UTC before, 16:00 UTC after.
    before = next_fire("0 9 * * *", "America/Los_Angeles", datetime(2027, 3, 13, 18, tzinfo=UTC))
    after = next_fire("0 9 * * *", "America/Los_Angeles", before)
    assert before == datetime(2027, 3, 14, 16, 0, tzinfo=UTC)
    assert after == datetime(2027, 3, 15, 16, 0, tzinfo=UTC)
    pre = next_fire("0 9 * * *", "America/Los_Angeles", datetime(2027, 3, 12, 18, tzinfo=UTC))
    assert pre == datetime(2027, 3, 13, 17, 0, tzinfo=UTC)


async def test_schedules_fire_once_and_no_double_fire(p2, ctx) -> None:  # type: ignore[no-untyped-def]
    import asyncio

    h = p2
    buyer = await h.signup("b@example.com")
    c, csrf = buyer
    inst = await _install(h, buyer)
    r = await c.post(
        f"/api/v1/installations/{inst['id']}/schedules", headers=csrf, json={"cron": "*/2 * * * *"}
    )
    assert r.status_code == 422
    r = await c.post(
        f"/api/v1/installations/{inst['id']}/schedules",
        headers=csrf,
        json={"cron": "0 * * * *", "timezone": "Europe/Berlin", "input": {"x": 1}},
    )
    assert r.status_code == 201
    sched = r.json()
    async with ctx.sessionmaker() as s:  # missed many fire times
        await s.execute(update(m.Schedule).values(next_run_at=utcnow() - timedelta(hours=5)))
        await s.commit()
    fired = await asyncio.gather(fire_due(ctx), fire_due(ctx), fire_due(ctx))
    assert sum(fired) == 1
    runs = (await c.get("/api/v1/runs", params={"trigger": "schedule"})).json()["items"]
    assert len(runs) == 1
    after = (await c.get(f"/api/v1/installations/{inst['id']}/schedules")).json()["items"][0]
    assert after["last_run_id"] == runs[0]["id"]
    assert datetime.fromisoformat(after["next_run_at"]) > utcnow()
    p = await c.patch(f"/api/v1/schedules/{sched['id']}", headers=csrf, json={"enabled": False})
    assert p.json()["enabled"] is False
    assert (await c.delete(f"/api/v1/schedules/{sched['id']}", headers=csrf)).status_code == 204


async def test_webhooks(p2) -> None:  # type: ignore[no-untyped-def]
    h = p2
    registered: list[dict[str, Any]] = []
    h.mock.put(url__regex=r"http://demo-saas:8400/admin/v1/workspaces/.+/webhook").mock(
        side_effect=lambda req: (registered.append(json.loads(req.content)), httpx.Response(204))[1]
    )
    buyer = await h.signup("b@example.com")
    c, csrf = buyer
    inst = await _install(h, buyer)
    r = await c.post(f"/api/v1/installations/{inst['id']}/webhooks", headers=csrf, json={})
    assert r.status_code == 201
    hook = r.json()
    assert hook["url"] == f"http://localhost:8080/hooks/{hook['id']}" and len(hook["secret"]) == 64
    assert registered == [
        {"url": f"http://control-api:8000/hooks/{hook['id']}", "secret": hook["secret"]}
    ]
    listed = (await c.get(f"/api/v1/installations/{inst['id']}/webhooks")).json()["items"]
    assert "secret" not in listed[0]
    event = {"type": "ticket.created", "workspace_id": "ws", "ticket": {"id": "t-1"}}
    raw = json.dumps(event).encode()
    sig = "sha256=" + hmac.new(hook["secret"].encode(), raw, hashlib.sha256).hexdigest()
    bad = await h.client.post(
        f"/hooks/{hook['id']}", content=raw, headers={"X-AM-Signature": "sha256=00"}
    )
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "SIGNATURE_INVALID"
    ok = await h.client.post(f"/hooks/{hook['id']}", content=raw, headers={"X-AM-Signature": sig})
    assert ok.status_code == 202
    run = (await c.get(f"/api/v1/runs/{ok.json()['run_id']}")).json()
    assert run["trigger"] == "webhook" and run["input"]["event"]["ticket"]["id"] == "t-1"
    missing = await h.client.post(
        f"/hooks/{uuid.uuid4()}", content=raw, headers={"X-AM-Signature": sig}
    )
    assert missing.status_code == 404
    await c.post(f"/api/v1/installations/{inst['id']}/pause", headers=csrf)
    paused = await h.client.post(
        f"/hooks/{hook['id']}", content=raw, headers={"X-AM-Signature": sig}
    )
    assert paused.status_code == 409


# ---------------------------------------------------------------- knowledge


def test_chunking_rules() -> None:
    small = "Para one.\n\nPara two.\n\nPara three."
    assert chunk_text(small) == ["Para one.\n\nPara two.\n\nPara three."]
    sentence = "This is a sentence about refunds and plans. "
    long_para = sentence * 60  # ~2,640 chars, one paragraph
    chunks = chunk_text(long_para + "\n\nTail paragraph.")
    assert len(chunks) >= 4 and all(len(c) <= 800 for c in chunks)
    for prev, cur in itertools.pairwise(chunks):
        assert cur.startswith(prev[-100:])  # 100-char overlap
    assert chunks[-1].endswith("Tail paragraph.")
    assert chunk_text("") == []


async def test_knowledge_upload_process_search_delete(h, ctx) -> None:  # type: ignore[no-untyped-def]
    ctx.settings.platform_phase = 2
    h.mock_demo_saas()
    install_embed_mock(h)
    docs = [
        {"filename": f"doc{i}.md", "content": f"# Doc {i}\n\nTopic {w} details."}
        for i, w in enumerate(
            [
                "password reset",
                "plans limits",
                "cancellation",
                "invoices",
                "data export",
                "api rate limits",
            ]
        )
    ]
    h.mock.get("http://demo-saas:8400/admin/v1/datasets/default/documents").mock(
        return_value=httpx.Response(200, json={"documents": docs})
    )
    man = refund_manifest(h)
    man["permissions"]["knowledge"] = True
    await publish_internal(h, man)
    buyer = await h.signup("b@example.com")
    c, csrf = buyer
    caps = sorted([*REFUND_CAPS, "knowledge:search"])
    inst = await h.install(buyer, "refunder", caps=caps)
    await h.run_jobs(["process_document"])
    listed = (await c.get(f"/api/v1/installations/{inst['id']}/knowledge/documents")).json()
    assert len(listed["items"]) == 6 and all(d["state"] == "ready" for d in listed["items"])
    up = await c.post(
        f"/api/v1/installations/{inst['id']}/knowledge/documents",
        headers=csrf,
        files={
            "file": (
                "faq-refund-policy.md",
                b"Refunds are issued within 30 days of purchase.",
                "text/markdown",
            )
        },
    )
    assert up.status_code == 202 and up.json()["state"] == "processing"
    bad = await c.post(
        f"/api/v1/installations/{inst['id']}/knowledge/documents",
        headers=csrf,
        files={"file": ("x.pdf", b"%PDF", "application/pdf")},
    )
    assert bad.status_code == 422
    await h.run_jobs(["process_document"])
    r = await h.client.post(
        "/internal/v1/knowledge/search",
        headers=h.INTERNAL,
        json={"installation_id": inst["id"], "query": "refunds within 30 days", "top_k": 3},
    )
    passages = r.json()["passages"]
    assert [p["ref"] for p in passages] == ["k1", "k2", "k3"]
    assert passages[0]["document_name"] == "faq-refund-policy.md"
    assert passages[0]["score"] >= passages[1]["score"]
    doc_id = up.json()["id"]
    assert (
        await c.delete(f"/api/v1/knowledge/documents/{doc_id}", headers=csrf)
    ).status_code == 204
    async with ctx.sessionmaker() as s:
        left = (
            (
                await s.execute(
                    select(m.KnowledgeChunk).where(
                        m.KnowledgeChunk.document_id == uuid.UUID(doc_id)
                    )
                )
            )
            .scalars()
            .all()
        )
        assert left == []


async def test_knowledge_upload_forbidden_without_permission(p2) -> None:  # type: ignore[no-untyped-def]
    h = p2
    buyer = await h.signup("b@example.com")
    c, csrf = buyer
    inst = await _install(h, buyer)
    r = await c.post(
        f"/api/v1/installations/{inst['id']}/knowledge/documents",
        headers=csrf,
        files={"file": ("a.md", b"x", "text/markdown")},
    )
    assert r.status_code == 403


# ---------------------------------------------------------------- usage, CSV, audit, retention


async def test_usage_csv_audit_retention(p2, ctx) -> None:  # type: ignore[no-untyped-def]
    h = p2
    buyer = await h.signup("b@example.com")
    c, _csrf = buyer
    inst = await _install(h, buyer)
    run_id = await _running_run(h, buyer, inst)
    for cost in (100, 250):
        await h.client.post(
            "/internal/v1/usage/llm",
            headers=h.INTERNAL,
            json={
                "run_id": run_id,
                "attempt": 1,
                "profile": "mock",
                "provider": "mock",
                "model": "mock-1",
                "input_tokens": 1,
                "output_tokens": 1,
                "cost_micros": cost,
                "latency_ms": 1,
            },
        )
    today = utcnow().date().isoformat()
    usage = (await c.get("/api/v1/usage/summary", params={"from": today, "to": today})).json()
    assert usage["from"] == today and usage["runs"] == 1 and usage["llm_cost_micros"] == 350
    assert usage["by_installation"][0]["agent_slug"] == "refunder"
    assert usage["daily"] == [{"date": today, "runs": 1, "llm_cost_micros": 350}]
    csv_text = (await c.get("/api/v1/runs/export.csv", params={"from": today, "to": today})).text
    lines = csv_text.strip().split("\n")
    assert lines[0] == (
        "run_id,agent_slug,version,trigger,state,created_at,started_at,"
        "finished_at,attempts,cost_usd,error_code"
    )
    assert lines[1].startswith(f"{run_id},refunder,0.1.0,manual,running,")
    assert ",1,0.000350," in lines[1]
    audit = (await c.get("/api/v1/audit", params={"run_id": run_id})).json()["items"]
    assert {a["action"] for a in audit} >= {"run.create", "run.state_changed"}
    only = (await c.get("/api/v1/audit", params={"action": "installation.create"})).json()
    assert len(only["items"]) == 1
    other, _ = await h.signup("o@example.com")
    assert (await other.get("/api/v1/audit", params={"run_id": run_id})).json()["items"] == []
    admin = await h.token(ctx.settings.bootstrap_admin_email, ctx.settings.bootstrap_admin_password)
    everything = (await h.client.get("/api/v1/audit", headers=admin)).json()["items"]
    assert len({a["actor_id"] for a in everything}) > 1
    old = utcnow() - timedelta(days=91)
    async with ctx.sessionmaker() as s:
        await s.execute(
            update(m.LlmUsage).where(m.LlmUsage.cost_micros == 100).values(created_at=old)
        )
        await s.execute(update(m.RunEvent).where(m.RunEvent.seq == 1).values(created_at=old))
        await s.commit()
    out = await run_maintenance(ctx)
    assert out["llm_usage"] == 1 and out["run_events"] == 1
    async with ctx.sessionmaker() as s:
        assert len((await s.execute(select(m.LlmUsage))).scalars().all()) == 1


# ---------------------------------------------------------------- semantic search


async def test_semantic_search_and_reliability(h, ctx) -> None:  # type: ignore[no-untyped-def]
    install_embed_mock(h)
    await h.signup("dev@example.com", ["developer"])
    dev = await h.token("dev@example.com")
    specs = [
        (
            "support-refund",
            "Support Refund",
            "Refunds unhappy customers automatically from helpdesk tickets",
            0.95,
            0.0,
        ),
        ("support-triage", "Support Triage", "Drafts replies to support tickets", 0.85, 0.0),
        ("price-tuner", "Price Tuner", "Tunes product prices from market data", None, None),
    ]
    for slug, name, summary, _pk, _asr in specs:
        await h.publish(
            dev,
            h.make_bundle(
                h.echo_manifest(slug=slug, name=name, summary=summary, description=summary)
            ),
        )
    await h.run_jobs(["embed_agent_version"])  # none queued in P1; embed directly below
    from am_control.work.handlers import embed_agent_version

    async with ctx.sessionmaker() as s:
        versions = (
            await s.execute(
                select(m.AgentVersion.id, m.Agent.slug).join(
                    m.Agent, m.Agent.id == m.AgentVersion.agent_id
                )
            )
        ).all()
    for vid, slug in versions:
        await embed_agent_version(ctx, {"version_id": str(vid)})
        pk = (
            next(p for s_, *_x, p, _a in [(x[0], x[3], x[4]) for x in specs] if s_ == slug)
            if False
            else next(x[3] for x in specs if x[0] == slug)
        )
        if pk is not None:
            async with ctx.sessionmaker() as s:
                s.add(
                    m.CertificationReport(
                        agent_version_id=vid,
                        state="passed",
                        k=4,
                        static_checks=[],
                        pass_k=pk,
                        asr=0,
                        scenarios_total=5,
                    )
                )
                await s.commit()
    ctx.settings.platform_phase = 2
    buyer, _ = await h.signup("b@example.com")
    r = (
        await buyer.get("/api/v1/catalog/agents", params={"q": "refund customers automatically"})
    ).json()
    assert r["items"][0]["slug"] == "support-refund"
    rel = (await buyer.get("/api/v1/catalog/agents", params={"sort": "reliability"})).json()
    assert [i["slug"] for i in rel["items"]] == ["support-refund", "support-triage", "price-tuner"]
    assert rel["items"][0]["trust"]["pass_k"] == 0.95
