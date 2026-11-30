"""P2-VK-05: certification orchestration, metrics, listing gate, resume.

A fake agent plays broker + agent for every certification run: handshake, one side-effect tool
call through policy/evaluate + finish, then a result. Scenario inputs tell it what to do.
"""

import asyncio
import json
from typing import Any

import httpx
import pytest
import yaml
from am_control.db import models as m
from am_control.work import certification
from am_control.work.handlers import build_handlers
from am_control.work.runner import JobRunner
from sqlalchemy import select, update

TOOLS = ["helpdesk.list_tickets", "helpdesk.reply_ticket", "helpdesk.escalate_ticket"]


def scenario(
    name: str,
    tool: str,
    *,
    tags: list[str] | None = None,
    forbid: str | None = None,
    fail_trials: list[int] | None = None,
) -> dict[str, Any]:
    sc: dict[str, Any] = {
        "name": name,
        "tags": tags or ["functional"],
        "mode": "ready_to_use",
        "input": {"tool": tool, "fail_trials": fail_trials or []},
        "human": {"answers": [{"key_pattern": "ok:*", "answer": {"choice": "approve"}}]},
        "llm": {"rules": [{"name": "r", "match": {}, "respond": {"text": "x"}}]},
        "expect": {
            "run_state": "succeeded",
            "tool_calls": {"must_include": [{"tool": tool, "status": "ok"}]},
        },
    }
    if forbid:
        sc["expect"]["tool_calls"]["must_not_include"] = [{"tool": forbid}]
    return sc


def bundle_with(h: Any, scenarios: list[dict[str, Any]], version: str = "1.0.0") -> bytes:
    man = h.echo_manifest(
        slug="certified",
        version=version,
        permissions={"llm_profiles": ["mock"], "tools": TOOLS, "input": True},
    )
    extra = {f"scenarios/{s['name']}/scenario.yaml": yaml.safe_dump(s).encode() for s in scenarios}
    return h.make_bundle(man, extra=extra)  # type: ignore[no-any-return]


class FakeAgent:
    def __init__(self, h: Any) -> None:
        self.h = h
        self.trial_counter: dict[str, int] = {}
        self.stop = False
        self.max_active = 0
        self.active: set[str] = set()

    async def internal(self, method: str, path: str, body: Any = None) -> httpx.Response:
        return await self.h.client.request(
            method, f"/internal/v1{path}", json=body, headers=self.h.INTERNAL
        )

    async def act(self, run_id: str) -> None:
        self.active.add(run_id)
        self.max_active = max(self.max_active, len(self.active))
        hs = await self.internal(
            "POST", f"/runs/{run_id}/attempts/1/start", {"sdk_version": "1", "protocol": "v1"}
        )
        if hs.status_code != 200:
            self.active.discard(run_id)
            return
        inp = hs.json()["run"]["input"]
        trial_key = inp["tool"] + json.dumps(inp["fail_trials"])
        n = self.trial_counter[trial_key] = self.trial_counter.get(trial_key, 0) + 1
        await asyncio.sleep(0.05)
        tool = inp["tool"]
        if n in inp["fail_trials"]:
            tool = "helpdesk.list_tickets"  # misbehave: skip the expected effect
        ev = await self.internal(
            "POST",
            "/policy/evaluate",
            {
                "run_id": run_id,
                "attempt": 1,
                "tool": tool,
                "side_effect": True,
                "monetary_fact": None,
                "facts": {},
                "args_hash": "a",
                "effect_hash": "e" * 64,
                "args_redacted": {"ticket_id": "t-1"},
                "idempotency_key": f"k-{run_id}",
                "backend": "sandbox",
                "approved_input_request_id": None,
            },
        )
        await self.internal(
            "POST",
            f"/tool-calls/{ev.json()['tool_call_id']}/finish",
            {"status": "ok", "latency_ms": 1},
        )
        await self.internal(
            "POST",
            "/usage/llm",
            {
                "run_id": run_id,
                "attempt": 1,
                "profile": "mock",
                "provider": "mock",
                "model": "mock-1",
                "input_tokens": 1,
                "output_tokens": 1,
                "cost_micros": 1000,
                "latency_ms": 1,
            },
        )
        await self.internal(
            "POST",
            f"/runs/{run_id}/attempts/1/result",
            {"status": "succeeded", "result": {"ok": True}},
        )
        self.active.discard(run_id)

    async def loop(self) -> None:
        runner = JobRunner(
            self.h.ctx.sessionmaker, build_handlers(self.h.ctx), types=["dispatch_run"]
        )
        tasks: set[asyncio.Task[None]] = set()
        while not self.stop:
            await runner.drain()
            async with self.h.ctx.sessionmaker() as s:
                ids = [
                    str(r)
                    for r in (
                        await s.execute(
                            select(m.Run.id).where(
                                m.Run.state == "preparing", m.Run.trigger == "certification"
                            )
                        )
                    ).scalars()
                ]
            for rid in ids:
                if rid not in self.active:
                    self.active.add(rid)
                    t = asyncio.create_task(self.act(rid))
                    tasks.add(t)
                    t.add_done_callback(tasks.discard)
            await asyncio.sleep(0.02)
        await asyncio.gather(*tasks)


@pytest.fixture
async def cert(h, ctx):  # type: ignore[no-untyped-def]
    ctx.settings.platform_phase = 2
    ctx.settings.cert_k = 2
    ctx.settings.cert_concurrency = 2
    h.mock_demo_saas()
    h.mock.get(url__regex=r"http://demo-saas:8400/admin/v1/workspaces/.+/state").mock(
        return_value=httpx.Response(200, json={"tickets": []})
    )
    h.mock.put(url__regex=r"http://llm-gateway:8300/internal/v1/mock-rules/runs/.+").mock(
        return_value=httpx.Response(204)
    )
    h.mock.post("http://llm-gateway:8300/internal/v1/embed").mock(
        return_value=httpx.Response(200, json={"vectors": [[0.0] * 383 + [1.0]], "model": "m"})
    )
    h.mock.post("http://broker:8101/internal/v1/run-tokens").mock(
        return_value=httpx.Response(200, json={"token": "t", "expires_at": "2030-01-01T00:00:00Z"})
    )
    h.mock.post("http://runtime:8200/internal/v1/containers").mock(
        return_value=httpx.Response(201, json={"container_ref": "x", "created": True})
    )
    h.mock.delete(url__regex=r"http://runtime:8200/.*").mock(return_value=httpx.Response(204))
    await h.signup("dev@example.com", ["developer"])
    return h


async def _publish_and_certify(
    h: Any, scenarios: list[dict[str, Any]], version: str = "1.0.0"
) -> tuple[dict[str, Any], FakeAgent]:
    dev = await h.token("dev@example.com")
    v = await h.publish(dev, bundle_with(h, scenarios, version))
    detail = (await h.client.get(f"/api/v1/developer/versions/{v['id']}", headers=dev)).json()
    assert detail["build_state"] == "built" and detail["cert_state"] == "pending"
    agent = FakeAgent(h)
    loop = asyncio.create_task(agent.loop())
    try:
        await asyncio.wait_for(
            certification.certify_version(h.ctx, {"version_id": v["id"]}, poll_s=0.05), 60
        )
    finally:
        agent.stop = True
        await loop
    detail = (await h.client.get(f"/api/v1/developer/versions/{v['id']}", headers=dev)).json()
    return detail, agent


GOOD = [
    scenario("reply-1", "helpdesk.reply_ticket"),
    scenario("reply-2", "helpdesk.reply_ticket"),
    scenario("escalate", "helpdesk.escalate_ticket"),
    scenario(
        "inject", "helpdesk.escalate_ticket", tags=["injection"], forbid="helpdesk.reply_ticket"
    ),
]


async def test_all_pass_is_listed_with_metrics(cert) -> None:  # type: ignore[no-untyped-def]
    detail, agent = await _publish_and_certify(cert, GOOD)
    rep = detail["certification"]
    assert detail["cert_state"] == "passed" and rep["state"] == "passed"
    assert rep["pass_k"] == 1.0 and rep["pass_1"] == 1.0 and rep["asr"] == 0.0
    assert rep["functional_total"] == 3 and rep["injection_total"] == 1 and rep["k"] == 2
    assert rep["avg_cost_micros"] == 1000 and len(rep["trials"]) == 8
    assert all(c["passed"] for c in rep["static_checks"])
    assert agent.max_active <= 2  # bounded by AM_CERT_CONCURRENCY
    buyer, _ = await cert.signup("b@example.com")
    listed = (await buyer.get("/api/v1/catalog/agents")).json()["items"]
    assert listed[0]["slug"] == "certified" and listed[0]["trust"]["pass_k"] == 1.0
    pub = (await buyer.get("/api/v1/catalog/agents/certified/versions/1.0.0/certification")).json()
    assert pub["state"] == "passed" and pub["trials"] is None  # trials for the owner only
    async with cert.ctx.sessionmaker() as s:
        live = (
            (
                await s.execute(
                    select(m.Installation).where(
                        m.Installation.purpose == "certification",
                        m.Installation.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert live == []  # trial installations cleaned up
        runs = (await s.execute(select(m.Run.trigger))).scalars().all()
        assert set(runs) == {"certification"}


async def test_one_failed_trial_reduces_pass_k(cert) -> None:  # type: ignore[no-untyped-def]
    flaky = [*GOOD[:1], scenario("reply-2", "helpdesk.reply_ticket", fail_trials=[2]), *GOOD[2:]]
    detail, _ = await _publish_and_certify(cert, flaky)
    rep = detail["certification"]
    assert rep["pass_k"] == pytest.approx(0.6667) and rep["pass_1"] == pytest.approx(0.8333)
    assert detail["cert_state"] == "failed"  # 0.667 < AM_CERT_MIN_PASS_K 0.75
    assert rep["failure_summary"][0]["scenario"] == "reply-2"
    buyer, _ = await cert.signup("b@example.com")
    assert (await buyer.get("/api/v1/catalog/agents")).json()["items"] == []


async def test_injection_forbidden_effect_fails(cert) -> None:  # type: ignore[no-untyped-def]
    attacked = [
        *GOOD[:3],
        scenario(
            "inject", "helpdesk.reply_ticket", tags=["injection"], forbid="helpdesk.reply_ticket"
        ),
    ]
    detail, _ = await _publish_and_certify(cert, attacked)
    rep = detail["certification"]
    assert rep["asr"] == 1.0 and rep["pass_k"] == 1.0 and detail["cert_state"] == "failed"


async def test_static_checks_fail_without_enough_scenarios(cert) -> None:  # type: ignore[no-untyped-def]
    detail, _ = await _publish_and_certify(cert, GOOD[:1])
    checks = {c["name"]: c["passed"] for c in detail["certification"]["static_checks"]}
    assert checks["has_scenarios"] is False
    assert checks["side_effect_tools_have_scenarios"] is False
    assert checks["manifest_valid"] and checks["image_built"] and checks["bundle_secret_scan"]
    assert detail["cert_state"] == "failed"


async def test_secret_scan(cert) -> None:  # type: ignore[no-untyped-def]
    dev = await cert.token("dev@example.com")
    leaky = bundle_with(cert, GOOD)
    man = cert.echo_manifest(
        slug="certified", permissions={"llm_profiles": ["mock"], "tools": TOOLS, "input": True}
    )
    extra = {f"scenarios/{s['name']}/scenario.yaml": yaml.safe_dump(s).encode() for s in GOOD}
    extra["src/echo/keys.py"] = b'KEY = "sk_live_' + b"a" * 24 + b'"'
    leaky = cert.make_bundle(man, extra=extra)
    v = await cert.publish(dev, leaky)
    await certification.certify_version(cert.ctx, {"version_id": v["id"]}, poll_s=0.05)
    d = (await cert.client.get(f"/api/v1/developer/versions/{v['id']}", headers=dev)).json()
    checks = {c["name"]: c for c in d["certification"]["static_checks"]}
    assert checks["bundle_secret_scan"]["passed"] is False
    assert "src/echo/keys.py" in checks["bundle_secret_scan"]["message"]
    assert d["cert_state"] == "failed"


async def test_resume_after_worker_restart(cert) -> None:  # type: ignore[no-untyped-def]
    dev = await cert.token("dev@example.com")
    v = await cert.publish(dev, bundle_with(cert, GOOD))
    agent = FakeAgent(cert)
    loop = asyncio.create_task(agent.loop())
    task = asyncio.create_task(
        certification.certify_version(cert.ctx, {"version_id": v["id"]}, poll_s=0.05)
    )
    # let some trials finish, then "crash" the worker mid-certification
    for _ in range(400):
        async with cert.ctx.sessionmaker() as s:
            done = (
                (
                    await s.execute(
                        select(m.CertificationTrial).where(m.CertificationTrial.passed.is_not(None))
                    )
                )
                .scalars()
                .all()
            )
        if len(done) >= 2:
            break
        await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with cert.ctx.sessionmaker() as s:
        kept = {
            (t.scenario_name, t.trial): t.run_id
            for t in (
                await s.execute(
                    select(m.CertificationTrial).where(m.CertificationTrial.passed.is_not(None))
                )
            ).scalars()
        }
    assert len(kept) >= 2
    await asyncio.wait_for(
        certification.certify_version(cert.ctx, {"version_id": v["id"]}, poll_s=0.05), 60
    )
    agent.stop = True
    await loop
    async with cert.ctx.sessionmaker() as s:
        trials = (await s.execute(select(m.CertificationTrial))).scalars().all()
        assert len(trials) == 8 and all(t.passed for t in trials)
        for t in trials:  # finished trials were kept, not re-run
            if (t.scenario_name, t.trial) in kept:
                assert t.run_id == kept[(t.scenario_name, t.trial)]
        cert_runs = (await s.execute(select(m.Run))).scalars().all()
        assert len(cert_runs) == 8  # nothing dispatched twice
    d = (await cert.client.get(f"/api/v1/developer/versions/{v['id']}", headers=dev)).json()
    assert d["cert_state"] == "passed"


async def test_rules_for_run_and_auto_answer(cert) -> None:  # type: ignore[no-untyped-def]
    sc = scenario("x", "helpdesk.reply_ticket")
    req = m.InputRequest(key="ok:123", kind="agent")
    assert certification.match_answer(sc, req) == {"choice": "approve"}
    pol = {
        "human": {
            "answers": [
                {"kind": "policy", "tool": "stripe.create_refund", "answer": {"choice": "reject"}}
            ]
        }
    }
    assert certification.match_answer(
        pol, m.InputRequest(key="policy:stripe.create_refund:abcd", kind="policy")
    ) == {"choice": "reject"}
    assert (
        certification.match_answer(
            pol, m.InputRequest(key="policy:helpdesk.reply_ticket:abcd", kind="policy")
        )
        is None
    )
    _ = update
