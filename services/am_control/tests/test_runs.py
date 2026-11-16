"""P1-VK-07 / P1-VK-08: run lifecycle with Postgres; broker and runtime mocked (respx).

The tests play the broker's role against /internal/v1, exactly as the real broker will.
"""

import asyncio
import json
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from am_control.db import models as m
from am_control.services.core import utcnow
from am_control.work.reconciler import Reconciler
from sqlalchemy import select, update


class Stack:
    """Buyer + installed echo + mocked broker/runtime; helpers to act as the broker."""

    def __init__(self, h: Any, client: httpx.AsyncClient, ctx: Any) -> None:
        self.h, self.client, self.ctx = h, client, ctx
        self.containers: dict[str, dict[str, Any]] = {}
        self.stops: list[str] = []
        self.tokens: list[dict[str, Any]] = []
        self.container_creates: list[dict[str, Any]] = []

    async def setup(self, manifest: dict[str, Any] | None = None) -> None:
        await self.h.signup("dev@example.com", ["developer"])
        dev = await self.h.token("dev@example.com")
        await self.h.publish(dev, self.h.make_bundle(manifest))
        self.h.mock_demo_saas()
        self.buyer = await self.h.signup("buyer@example.com")
        self.inst = await self.h.install(self.buyer, (manifest or {}).get("slug", "echo"))
        mock = self.h.mock

        def token(request: httpx.Request) -> httpx.Response:
            self.tokens.append(json.loads(request.content))
            return httpx.Response(200, json={"token": "tok", "expires_at": "2026-12-01T00:00:00Z"})

        def create(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            self.container_creates.append(body)
            ref = f"am-run-{body['run_id']}-{body['attempt']}"
            created = ref not in self.containers
            self.containers.setdefault(ref, {"container_ref": ref, "state": "running"})
            return httpx.Response(
                201 if created else 200, json={"container_ref": ref, "created": created}
            )

        def status(request: httpx.Request) -> httpx.Response:
            ref = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(
                200, json=self.containers.get(ref, {"container_ref": ref, "state": "missing"})
            )

        def stop(request: httpx.Request) -> httpx.Response:
            ref = request.url.path.split("/")[-2]
            self.stops.append(ref)
            if ref in self.containers:
                self.containers[ref]["state"] = "exited"
                self.containers[ref]["exit_code"] = 143
            return httpx.Response(202, json={})

        mock.post("http://broker:8101/internal/v1/run-tokens").mock(side_effect=token)
        mock.post("http://runtime:8200/internal/v1/containers").mock(side_effect=create)
        mock.get(url__regex=r"http://runtime:8200/internal/v1/containers/[^/]+$").mock(
            side_effect=status
        )
        mock.post(url__regex=r"http://runtime:8200/internal/v1/containers/.+/stop").mock(
            side_effect=stop
        )
        mock.delete(url__regex=r"http://runtime:8200/internal/v1/containers/.+").mock(
            return_value=httpx.Response(204)
        )

    async def start_run(self, input: dict[str, Any] | None = None) -> str:
        c, csrf = self.buyer
        r = await c.post(
            f"/api/v1/installations/{self.inst['id']}/runs", headers=csrf, json={"input": input}
        )
        assert r.status_code == 201, r.text
        return str(r.json()["id"])

    async def dispatch(self) -> None:
        await self.h.run_jobs(["dispatch_run"])

    async def internal(self, method: str, path: str, body: Any = None) -> httpx.Response:
        return await self.client.request(
            method, f"/internal/v1{path}", json=body, headers=self.h.INTERNAL
        )

    async def handshake(self, run_id: str, attempt: int = 1) -> httpx.Response:
        return await self.internal(
            "POST",
            f"/runs/{run_id}/attempts/{attempt}/start",
            {"sdk_version": "0.1.0", "protocol": "v1"},
        )

    async def result(self, run_id: str, attempt: int = 1, **body: Any) -> httpx.Response:
        payload = {"status": "succeeded", "result": {"ok": True}, **body}
        return await self.internal("POST", f"/runs/{run_id}/attempts/{attempt}/result", payload)

    async def run(self, run_id: str) -> dict[str, Any]:
        return dict((await self.buyer[0].get(f"/api/v1/runs/{run_id}")).json())

    async def events(self, run_id: str) -> list[dict[str, Any]]:
        r = await self.buyer[0].get(f"/api/v1/runs/{run_id}/events")
        return list(r.json()["items"])

    async def make_due(self, run_id: str) -> None:
        async with self.ctx.sessionmaker() as s:
            await s.execute(
                update(m.Job)
                .where(m.Job.state == "queued")
                .values(run_at=utcnow() - timedelta(seconds=1))
            )
            await s.commit()

    async def reconcile(self) -> None:
        await Reconciler(self.ctx).tick()


@pytest.fixture
async def stack(h, client, ctx) -> Stack:  # type: ignore[no-untyped-def]
    s = Stack(h, client, ctx)
    await s.setup()
    return s


def _states(events: list[dict[str, Any]]) -> list[str]:
    return [e["payload"]["to"] for e in events if e["type"] == "state_changed"]


async def test_happy_path(stack: Stack) -> None:
    run_id = await stack.start_run({"behaviour": "ok"})
    assert (await stack.run(run_id))["state"] == "queued"
    await stack.dispatch()
    run = await stack.run(run_id)
    assert run["state"] == "preparing" and run["current_attempt"] == 1
    tok = stack.tokens[0]
    assert tok["capabilities"] == ["input:ask", "llm:mock", "tool:helpdesk.list_tickets"]
    assert tok["ttl_s"] == 7200 and tok["mode"] == "ready_to_use" and tok["agent_slug"] == "echo"
    cc = stack.container_creates[0]
    assert cc["image_ref"].startswith("localhost:5001/agents/echo@sha256:")
    assert set(cc["env"]) == {
        "PLATFORM_BROKER_URL",
        "PLATFORM_RUN_TOKEN",
        "PLATFORM_RUN_ID",
        "PLATFORM_ATTEMPT",
    }
    assert cc["env"]["PLATFORM_ATTEMPT"] == "1" and cc["resources"]["memory_mb"] == 256
    hs = await stack.handshake(run_id)
    assert hs.status_code == 200, hs.text
    body = hs.json()
    assert body["config"] == {"message": "hello"} and body["mode"] == "ready_to_use"
    assert (
        body["run"]["input"] == {"behaviour": "ok"} and body["limits"]["max_input_wait_s"] == 3600
    )
    assert (await stack.handshake(run_id)).json() == body  # idempotent
    hb = await stack.internal("POST", f"/runs/{run_id}/attempts/1/heartbeat", {})
    assert hb.json() == {"cancel_requested": False}
    st = (await stack.internal("GET", f"/runs/{run_id}/status")).json()
    assert st["state"] == "running" and st["installation_enabled"] is True
    r = await stack.internal(
        "POST",
        "/usage/llm",
        {
            "run_id": run_id,
            "attempt": 1,
            "profile": "mock",
            "provider": "mock",
            "model": "mock-1",
            "input_tokens": 10,
            "output_tokens": 5,
            "cost_micros": 123,
            "latency_ms": 5,
        },
    )
    assert r.status_code == 204
    r = await stack.internal(
        "POST",
        "/tool-calls",
        {
            "run_id": run_id,
            "attempt": 1,
            "tool": "helpdesk.list_tickets",
            "side_effect": False,
            "backend": "sandbox",
            "args_hash": "h",
            "args_redacted": {"status": "open"},
            "decision": "allow",
            "status": "ok",
            "latency_ms": 3,
        },
    )
    assert r.status_code == 201
    res = await stack.result(run_id, result={"message": "hello", "attempt": 1})
    assert res.json() == {"recorded": True, "state": "succeeded"}
    assert (await stack.result(run_id)).json() == {"recorded": False, "state": "succeeded"}
    run = await stack.run(run_id)
    assert run["state"] == "succeeded" and run["result"] == {"message": "hello", "attempt": 1}
    assert run["cost_micros"] == 123 and run["started_at"] and run["finished_at"]
    events = await stack.events(run_id)
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert _states(events) == ["queued", "preparing", "running", "succeeded"]
    types = [e["type"] for e in events]
    assert "llm_call" in types and "tool_call" in types and "attempt_started" in types
    async with stack.ctx.sessionmaker() as s:
        jobs = (
            (await s.execute(select(m.Job).where(m.Job.type == "cleanup_container")))
            .scalars()
            .all()
        )
        assert len(jobs) == 1 and jobs[0].payload["container_ref"] == f"am-run-{run_id}-1"
        audits = (
            (
                await s.execute(
                    select(m.AuditEvent.action).where(m.AuditEvent.run_id == uuid.UUID(run_id))
                )
            )
            .scalars()
            .all()
        )
        assert audits.count("run.state_changed") == 3 and "run.create" in audits


async def test_dispatch_is_noop_when_rerun_and_two_workers_never_double_dispatch(
    stack: Stack,
) -> None:
    run_id = await stack.start_run()
    from am_control.work.handlers import dispatch_run

    await asyncio.gather(*(dispatch_run(stack.ctx, {"run_id": run_id}) for _ in range(5)))
    assert len(stack.container_creates) == 1
    await dispatch_run(stack.ctx, {"run_id": run_id})  # re-run → no-op
    assert len(stack.container_creates) == 1
    async with stack.ctx.sessionmaker() as s:
        attempts = (await s.execute(select(m.RunAttempt))).scalars().all()
        assert [a.attempt for a in attempts] == [1]


async def test_ask_answer_flow_and_long_poll(stack: Stack, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "am_control.work.handlers._send_smtp",
        lambda host, port, frm, to, subject, body: sent.append((to, body)),
    )
    run_id = await stack.start_run({"behaviour": "ask"})
    await stack.dispatch()
    await stack.handshake(run_id)
    schema = {
        "type": "object",
        "x-ui": "choices",
        "required": ["choice"],
        "additionalProperties": False,
        "properties": {
            "choice": {"type": "string", "enum": ["approve", "reject"]},
            "comment": {"type": "string", "maxLength": 1000},
        },
    }
    req = {
        "attempt": 1,
        "kind": "agent",
        "key": "echo-ask",
        "title": "Approve?",
        "prompt": "Please approve",
        "schema": schema,
        "timeout_s": 600,
        "preview": {"blocks": [{"type": "text", "text": "hi"}]},
    }
    r = await stack.internal("POST", f"/runs/{run_id}/input-requests", req)
    assert r.status_code == 200 and r.json()["created"] is True
    rid = r.json()["id"]
    again = await stack.internal("POST", f"/runs/{run_id}/input-requests", req)
    assert again.json()["created"] is False and again.json()["id"] == rid
    assert (await stack.run(run_id))["state"] == "waiting_input"
    assert (await stack.run(run_id))["open_input_request_ids"] == [rid]
    await stack.h.run_jobs(["send_email"])
    assert sent and sent[0][0] == "buyer@example.com" and f"/approvals/{rid}" in sent[0][1]
    c, csrf = stack.buyer
    inbox = (await c.get("/api/v1/input-requests")).json()["items"]
    assert [i["id"] for i in inbox] == [rid] and inbox[0]["agent"]["slug"] == "echo"
    bad = await c.post(
        f"/api/v1/input-requests/{rid}/answer", headers=csrf, json={"answer": {"choice": "maybe"}}
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "ANSWER_INVALID"

    async def answer_later() -> float:
        await asyncio.sleep(0.6)
        loop = asyncio.get_running_loop()
        t = loop.time()
        ok = await c.post(
            f"/api/v1/input-requests/{rid}/answer",
            headers=csrf,
            json={"answer": {"choice": "approve"}},
        )
        assert ok.status_code == 200
        return t

    loop = asyncio.get_running_loop()
    poll = asyncio.create_task(stack.internal("GET", f"/runs/{run_id}/input-requests/{rid}?wait=5"))
    answered_at = await answer_later()
    resp = await poll
    assert loop.time() - answered_at < 0.6  # returns within 600 ms of the answer
    assert resp.json()["state"] == "answered" and resp.json()["answer"] == {"choice": "approve"}
    assert (await stack.run(run_id))["state"] == "running"
    dup = await c.post(
        f"/api/v1/input-requests/{rid}/answer", headers=csrf, json={"answer": {"choice": "approve"}}
    )
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "NOT_OPEN"
    byk = await stack.internal("GET", f"/runs/{run_id}/input-requests/by-key/echo-ask")
    assert byk.json()["state"] == "answered"
    await stack.result(run_id, result={"choice": "approve"})
    assert (await stack.run(run_id))["state"] == "succeeded"


async def test_crash_then_retry_succeeds_and_input_request_reopens(stack: Stack) -> None:
    run_id = await stack.start_run({"behaviour": "crash"})
    await stack.dispatch()
    await stack.handshake(run_id)
    req = {
        "attempt": 1,
        "kind": "agent",
        "key": "k1",
        "title": "t",
        "prompt": "p",
        "schema": {"type": "object"},
        "timeout_s": 60,
    }
    rid = (await stack.internal("POST", f"/runs/{run_id}/input-requests", req)).json()["id"]
    stack.containers[f"am-run-{run_id}-1"].update(state="exited", exit_code=3)
    await stack.reconcile()
    run = await stack.run(run_id)
    assert run["state"] == "queued" and run["error"] is None
    async with stack.ctx.sessionmaker() as s:
        att = (await s.execute(select(m.RunAttempt))).scalar_one()
        assert (att.outcome, att.error_code, att.exit_code) == ("crashed", "AGENT_EXITED", 3)
        ir = await s.get(m.InputRequest, uuid.UUID(rid))
        assert ir is not None and ir.state == "cancelled"
        job = (
            await s.execute(select(m.Job).where(m.Job.dedupe_key == f"dispatch:{run_id}:2"))
        ).scalar_one()
        assert 3 < (job.run_at - utcnow()).total_seconds() <= 5
    # attempt 1 is superseded once attempt 2 exists
    await stack.make_due(run_id)
    await stack.dispatch()
    sup = await stack.internal("POST", f"/runs/{run_id}/attempts/1/heartbeat", {})
    assert sup.status_code == 409 and sup.json()["error"]["code"] == "ATTEMPT_SUPERSEDED"
    assert (await stack.handshake(run_id, 2)).status_code == 200
    req["attempt"] = 2
    re = (await stack.internal("POST", f"/runs/{run_id}/input-requests", req)).json()
    assert re["id"] == rid and re["created"] is True and re["state"] == "open"  # reopened
    await stack.internal("POST", f"/runs/{run_id}/attempts/2/heartbeat", {})
    c, csrf = stack.buyer
    await c.post(f"/api/v1/input-requests/{rid}/answer", headers=csrf, json={"answer": {}})
    assert (await stack.result(run_id, 2)).json()["state"] == "succeeded"
    events = await stack.events(run_id)
    assert _states(events) == [
        "queued",
        "preparing",
        "running",
        "waiting_input",
        "queued",
        "preparing",
        "running",
        "waiting_input",
        "running",
        "succeeded",
    ]


async def test_oom_and_third_failure_fails(stack: Stack) -> None:
    run_id = await stack.start_run({"behaviour": "oom"})
    for attempt in (1, 2, 3):
        await stack.make_due(run_id)
        await stack.dispatch()
        await stack.handshake(run_id, attempt)
        stack.containers[f"am-run-{run_id}-{attempt}"].update(
            state="exited", exit_code=137, oom_killed=attempt == 1
        )
        await stack.reconcile()
    run = await stack.run(run_id)
    assert run["state"] == "failed" and run["current_attempt"] == 3
    assert run["error"] == {
        "code": "AGENT_OUT_OF_MEMORY",
        "message": "AGENT_OUT_OF_MEMORY",
        "retryable": True,
    }
    async with stack.ctx.sessionmaker() as s:
        outcomes = [
            a.outcome
            for a in (
                await s.execute(select(m.RunAttempt).order_by(m.RunAttempt.attempt))
            ).scalars()
        ]
        assert outcomes == ["oom", "oom", "oom"]


async def test_exit_zero_without_result_and_missing_container(stack: Stack) -> None:
    run_id = await stack.start_run()
    await stack.dispatch()
    stack.containers[f"am-run-{run_id}-1"].update(state="exited", exit_code=0)
    await stack.reconcile()  # crashed before handshake (still preparing)
    await stack.make_due(run_id)
    await stack.dispatch()
    del stack.containers[f"am-run-{run_id}-2"]  # container vanished
    await stack.reconcile()
    async with stack.ctx.sessionmaker() as s:
        codes = [
            a.error_code
            for a in (
                await s.execute(select(m.RunAttempt).order_by(m.RunAttempt.attempt))
            ).scalars()
        ]
    assert codes == ["AGENT_EXITED_WITHOUT_RESULT", "AGENT_EXITED"]


async def test_heartbeat_loss_and_prepare_timeout(stack: Stack) -> None:
    run_id = await stack.start_run()
    await stack.dispatch()
    await stack.handshake(run_id)
    async with stack.ctx.sessionmaker() as s:
        await s.execute(
            update(m.RunAttempt).values(last_heartbeat_at=utcnow() - timedelta(seconds=31))
        )
        await s.commit()
    await stack.reconcile()
    assert f"am-run-{run_id}-1" in stack.stops
    async with stack.ctx.sessionmaker() as s:
        att = (await s.execute(select(m.RunAttempt))).scalar_one()
        assert (att.outcome, att.error_code) == ("lost", "HEARTBEAT_LOST")
    assert (await stack.run(run_id))["state"] == "queued"
    await stack.make_due(run_id)
    await stack.dispatch()  # attempt 2 stays preparing (never handshakes)
    async with stack.ctx.sessionmaker() as s:
        await s.execute(
            update(m.RunAttempt)
            .where(m.RunAttempt.attempt == 2)
            .values(created_at=utcnow() - timedelta(seconds=181))
        )
        await s.commit()
    await stack.reconcile()
    async with stack.ctx.sessionmaker() as s:
        att2 = (await s.execute(select(m.RunAttempt).where(m.RunAttempt.attempt == 2))).scalar_one()
        assert (att2.outcome, att2.error_code) == ("lost", "PREPARE_TIMEOUT")


async def test_active_timeout_is_not_retried(stack: Stack) -> None:
    run_id = await stack.start_run()
    await stack.dispatch()
    await stack.handshake(run_id)
    async with stack.ctx.sessionmaker() as s:
        await s.execute(update(m.Run).values(running_since=utcnow() - timedelta(seconds=601)))
        await s.commit()
    await stack.reconcile()
    run = await stack.run(run_id)
    assert run["state"] == "failed" and run["error"]["code"] == "ACTIVE_TIMEOUT"
    assert run["error"]["retryable"] is False and run["active_seconds_used"] >= 600


async def test_cancel_queued_running_and_waiting(stack: Stack) -> None:
    c, csrf = stack.buyer
    q = await stack.start_run()
    r = await c.post(f"/api/v1/runs/{q}/cancel", headers=csrf)
    assert r.status_code == 202 and r.json()["state"] == "cancelled"
    again = await c.post(f"/api/v1/runs/{q}/cancel", headers=csrf)
    assert again.status_code == 409 and again.json()["error"]["code"] == "RUN_NOT_CANCELLABLE"
    await stack.dispatch()  # the queued dispatch job finds a cancelled run: no-op
    assert stack.container_creates == []

    run_id = await stack.start_run({"behaviour": "sleep"})
    await stack.dispatch()
    await stack.handshake(run_id)
    r = await c.post(f"/api/v1/runs/{run_id}/cancel", headers=csrf)
    assert r.json()["state"] == "cancelling"
    hb = await stack.internal("POST", f"/runs/{run_id}/attempts/1/heartbeat", {})
    assert hb.json() == {"cancel_requested": True}
    st = await stack.internal("GET", f"/runs/{run_id}/status")
    assert st.json()["cancel_requested"] is True
    await stack.reconcile()  # stop requested → container exited (mock) → next tick cancels
    await stack.reconcile()
    assert (await stack.run(run_id))["state"] == "cancelled"
    assert stack.stops.count(f"am-run-{run_id}-1") == 1
    late = await stack.handshake(run_id)
    assert late.status_code == 409 and late.json()["error"]["code"] == "RUN_CANCELLED"

    w = await stack.start_run({"behaviour": "ask"})
    await stack.dispatch()
    await stack.handshake(w)
    rid = (
        await stack.internal(
            "POST",
            f"/runs/{w}/input-requests",
            {
                "attempt": 1,
                "kind": "agent",
                "key": "a",
                "title": "t",
                "prompt": "p",
                "schema": {"type": "object"},
                "timeout_s": 60,
            },
        )
    ).json()["id"]
    await c.post(f"/api/v1/runs/{w}/cancel", headers=csrf)
    # the agent posts a failed result while cancelling → run cancelled
    await stack.result(
        w, status="failed", error={"code": "RUN_CANCELLED", "message": "x", "retryable": False}
    )
    assert (await stack.run(w))["state"] == "cancelled"
    ir = (await c.get(f"/api/v1/input-requests/{rid}")).json()
    assert ir["state"] == "cancelled"


async def test_result_rules(h, client, ctx) -> None:  # type: ignore[no-untyped-def]
    stack = Stack(h, client, ctx)
    await stack.setup(
        h.echo_manifest(
            result_schema={
                "type": "object",
                "required": ["message"],
                "properties": {"message": {"type": "string"}},
            }
        )
    )
    run_id = await stack.start_run()
    await stack.dispatch()
    await stack.handshake(run_id)
    r = await stack.result(run_id, result={"nope": 1})
    assert r.json() == {"recorded": True, "state": "failed"}
    run = await stack.run(run_id)
    assert run["error"]["code"] == "RESULT_INVALID" and run["error"]["retryable"] is False
    # retryable failure → retry
    run2 = await stack.start_run()
    await stack.dispatch()
    await stack.handshake(run2)
    r = await stack.result(
        run2, status="failed", error={"code": "TEMP", "message": "later", "retryable": True}
    )
    assert r.json()["state"] == "queued"


async def test_events_dedupe_validation_and_concurrency(stack: Stack) -> None:
    run_id = await stack.start_run()
    await stack.dispatch()
    await stack.handshake(run_id)
    now = utcnow().isoformat()

    def ev(i: int, type_: str = "log", payload: Any = None) -> dict[str, Any]:
        return {
            "client_event_id": f"e{i}",
            "type": type_,
            "occurred_at": now,
            "payload": payload if payload is not None else {"level": "info", "message": f"m{i}"},
        }

    r = await stack.internal(
        "POST",
        f"/runs/{run_id}/attempts/1/events",
        {
            "events": [
                ev(1),
                ev(2, "progress", {"percent": 50, "message": "half"}),
                ev(3, "state_changed", {}),
                ev(4, "metric", {"name": "x"}),
            ]
        },
    )
    body = r.json()
    assert body["accepted"] == 2
    assert {x["code"] for x in body["rejected"]} == {"EVENT_TYPE_NOT_ALLOWED", "VALIDATION_ERROR"}
    await stack.internal("POST", f"/runs/{run_id}/attempts/1/events", {"events": [ev(1)]})

    async def batch(start: int) -> None:
        await stack.internal(
            "POST",
            f"/runs/{run_id}/attempts/1/events",
            {"events": [ev(i) for i in range(start, start + 20)]},
        )

    await asyncio.gather(*(batch(100 + 20 * k) for k in range(5)))
    events = await stack.events(run_id)
    seqs = [e["seq"] for e in events]
    assert seqs == list(range(1, len(seqs) + 1))
    agent = [e for e in events if e["source"] == "agent"]
    assert len(agent) == 2 + 100  # e1 deduplicated


async def test_actions_claim_complete_cases(stack: Stack) -> None:
    run_id = await stack.start_run()
    await stack.dispatch()
    await stack.handshake(run_id)
    path = f"/runs/{run_id}/actions"
    claim = {"attempt": 1, "key": "reply:t-1", "claim_token": "A"}
    assert (await stack.internal("POST", f"{path}/claim", claim)).json() == {
        "status": "claimed",
        "result": None,
    }
    assert (await stack.internal("POST", f"{path}/claim", claim)).json()["status"] == "claimed"
    other = {**claim, "claim_token": "B"}
    assert (await stack.internal("POST", f"{path}/claim", other)).json()["status"] == "in_doubt"
    bad = await stack.internal("POST", f"{path}/complete", {**other, "result": {}})
    assert bad.status_code == 409
    forced = await stack.internal(
        "POST", f"{path}/complete", {**other, "result": {"x": 1}, "force": True}
    )
    assert forced.json() == {"status": "completed"}
    done = await stack.internal("POST", f"{path}/claim", claim)
    assert done.json() == {"status": "completed", "result": {"x": 1}}
    again = await stack.internal("POST", f"{path}/complete", {**claim, "result": {"y": 2}})
    assert again.json() == {"status": "completed"}


async def test_backends_policy_evaluate_and_finish(stack: Stack) -> None:
    run_id = await stack.start_run()
    await stack.dispatch()
    await stack.handshake(run_id)
    inst = stack.inst["id"]
    r = await stack.internal("GET", f"/installations/{inst}/backends/helpdesk")
    assert r.json() == {
        "backend": "sandbox",
        "workspace_id": stack.inst["sandbox_workspace_id"],
        "secret": None,
    }
    assert (await stack.internal("GET", f"/installations/{inst}/backends/tax")).json()[
        "backend"
    ] == "local"
    body = {
        "run_id": run_id,
        "attempt": 1,
        "tool": "helpdesk.reply_ticket",
        "side_effect": True,
        "monetary_fact": None,
        "facts": {},
        "args_hash": "a",
        "effect_hash": "e" * 64,
        "args_redacted": {"ticket_id": "t-1"},
        "idempotency_key": "reply-t-1",
        "backend": "sandbox",
        "approved_input_request_id": None,
    }
    first = (await stack.internal("POST", "/policy/evaluate", body)).json()
    assert first["decision"] == "allow" and first["tool_call_id"]
    second = (await stack.internal("POST", "/policy/evaluate", body)).json()
    assert second["tool_call_id"] == first["tool_call_id"]  # idempotent per effect
    tc = first["tool_call_id"]
    fin = {"status": "ok", "error_code": None, "latency_ms": 12}
    assert (await stack.internal("POST", f"/tool-calls/{tc}/finish", fin)).status_code == 204
    assert (await stack.internal("POST", f"/tool-calls/{tc}/finish", fin)).status_code == 204
    conflict = await stack.internal(
        "POST", f"/tool-calls/{tc}/finish", {"status": "error", "latency_ms": 1}
    )
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "CONFLICT"
    events = [e for e in await stack.events(run_id) if e["type"] == "tool_call"]
    assert events[-1]["payload"] == {
        "tool": "helpdesk.reply_ticket",
        "decision": "allow",
        "status": "ok",
        "error_code": None,
        "args_redacted": {"ticket_id": "t-1"},
        "backend": "sandbox",
    }
    unauth = await stack.client.get(f"/internal/v1/runs/{run_id}/status")
    assert unauth.status_code == 401


async def test_sse_stream_orders_events_and_closes(stack: Stack) -> None:
    run_id = await stack.start_run()
    c, _ = stack.buyer

    async def drive() -> None:
        await asyncio.sleep(0.2)
        await stack.dispatch()
        await stack.handshake(run_id)
        await stack.result(run_id)

    driver = asyncio.create_task(drive())
    seqs: list[int] = []
    states: list[str] = []
    async with c.stream("GET", f"/api/v1/runs/{run_id}/stream") as resp:
        assert resp.headers["content-type"].startswith("text/event-stream")
        event = None
        async for line in resp.aiter_lines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: ") and event == "run_event":
                seqs.append(json.loads(line[6:])["seq"])
            elif line.startswith("data: ") and event == "run_state":
                states.append(json.loads(line[6:])["state"])
    await driver
    assert seqs == sorted(seqs) and seqs[0] == 1 and len(seqs) >= 4
    assert states[-1] == "succeeded"
    # reconnect with Last-Event-ID only replays newer events
    async with c.stream(
        "GET", f"/api/v1/runs/{run_id}/stream", headers={"Last-Event-ID": str(seqs[-2])}
    ) as resp:
        replay = [
            json.loads(line[6:])["seq"]
            async for line in resp.aiter_lines()
            if line.startswith("data: ") and '"seq"' in line
        ]
    assert replay == [seqs[-1]]


async def test_run_list_filters_and_input_validation(stack: Stack) -> None:
    c, csrf = stack.buyer
    bad = await c.post(
        f"/api/v1/installations/{stack.inst['id']}/runs",
        headers=csrf,
        json={"input": {"behaviour": "fly"}},
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "VALIDATION_ERROR"
    a = await stack.start_run()
    b = await stack.start_run()
    await c.post(f"/api/v1/runs/{a}/cancel", headers=csrf)
    listed = (await c.get("/api/v1/runs")).json()["items"]
    assert [r["id"] for r in listed] == [b, a]
    only = (await c.get("/api/v1/runs", params={"state": "cancelled"})).json()["items"]
    assert [r["id"] for r in only] == [a]
    page1 = (await c.get("/api/v1/runs", params={"limit": 1})).json()
    page2 = (
        await c.get("/api/v1/runs", params={"limit": 1, "cursor": page1["next_cursor"]})
    ).json()
    assert [page1["items"][0]["id"], page2["items"][0]["id"]] == [b, a]
    other, _ = await stack.h.signup("x@example.com")
    assert (await other.get(f"/api/v1/runs/{a}")).status_code == 404
    assert (await other.get("/api/v1/runs")).json()["items"] == []
