"""P1-VK-04: publishing, bundle safety, builds, job runner."""

import io
import tarfile
from datetime import timedelta

import httpx
from am_control.db import models as m
from am_control.services.core import enqueue, utcnow
from am_control.work.runner import JobRunner
from sqlalchemy import select, update


def _tar(entries: list[tuple[tarfile.TarInfo, bytes]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for info, data in entries:
            if info.isfile():
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            else:
                tar.addfile(info)
    return buf.getvalue()


def _info(name: str, kind: bytes = tarfile.REGTYPE, link: str = "") -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type = kind
    info.linkname = link
    return info


async def _publish(
    client: httpx.AsyncClient, headers: dict[str, str], data: bytes
) -> httpx.Response:
    return await client.post(
        "/api/v1/developer/versions",
        headers=headers,
        files={"bundle": ("b.tar.gz", data, "application/gzip")},
    )


async def test_publish_build_success_lists_agent(client: httpx.AsyncClient, h, ctx) -> None:  # type: ignore[no-untyped-def]
    await h.signup("dev@example.com", ["developer"])
    dev = await h.token("dev@example.com")
    r = await _publish(client, dev, h.make_bundle())
    assert r.status_code == 202, r.text
    v = r.json()
    assert v["build_state"] == "pending" and v["cert_state"] == "not_required"
    assert v["capabilities"] == ["input:ask", "llm:mock", "tool:helpdesk.list_tickets"]
    assert (
        ctx.settings.data_dir
        and (await client.get(f"/api/v1/developer/versions/{v['id']}", headers=dev)).json()[
            "build_state"
        ]
        == "pending"
    )
    h.mock_build("succeeded")
    assert await h.run_jobs(["build_version"]) == 1
    detail = (await client.get(f"/api/v1/developer/versions/{v['id']}", headers=dev)).json()
    assert detail["build_state"] == "built" and detail["image_digest"] == "sha256:" + "a" * 64
    assert detail["published_at"] and detail["build_log_tail"] == "step 1\nstep 2"
    agents = (await client.get("/api/v1/developer/agents", headers=dev)).json()["items"]
    assert agents[0]["listed"] is True and agents[0]["latest_version"]["version"] == "0.1.0"
    build_req = h.mock.calls[0].request
    assert b'"entrypoint_module":"echo"' in build_req.content.replace(b" ", b"")
    h.mock.get("http://runtime:8200/internal/v1/builds/b-1/log").mock(
        return_value=httpx.Response(200, text="full log")
    )
    log = await client.get(f"/api/v1/developer/versions/{v['id']}/build-log", headers=dev)
    assert log.text == "full log"


async def test_build_failure_reflected(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    await h.signup("dev@example.com", ["developer"])
    dev = await h.token("dev@example.com")
    v = (await _publish(client, dev, h.make_bundle())).json()
    h.mock_build("failed")
    await h.run_jobs(["build_version"])
    detail = (await client.get(f"/api/v1/developer/versions/{v['id']}", headers=dev)).json()
    assert detail["build_state"] == "failed" and detail["build_error"] == "pip failed"
    agents = (await client.get("/api/v1/developer/agents", headers=dev)).json()["items"]
    assert agents[0]["listed"] is False


async def test_malicious_bundles_rejected(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    await h.signup("dev@example.com", ["developer"])
    dev = await h.token("dev@example.com")
    good = (_info("agent.yaml"), b"x")
    cases = {
        "traversal": [good, (_info("../evil"), b"x")],
        "absolute": [good, (_info("/etc/passwd"), b"x")],
        "symlink": [good, (_info("link", tarfile.SYMTYPE, "/etc/passwd"), b"")],
        "hardlink": [good, (_info("hl", tarfile.LNKTYPE, "agent.yaml"), b"")],
        "device": [good, (_info("dev", tarfile.CHRTYPE), b"")],
        "no-manifest": [(_info("x.txt"), b"x")],
    }
    for name, entries in cases.items():
        r = await _publish(client, dev, _tar(entries))
        assert r.status_code == 422, name
        assert r.json()["error"]["code"] == "BUNDLE_INVALID", name
    r = await _publish(client, dev, b"not a tarball")
    assert r.json()["error"]["code"] == "BUNDLE_INVALID"
    many = [good] + [(_info(f"f{i}"), b"") for i in range(2001)]
    assert (await _publish(client, dev, _tar(many))).json()["error"]["code"] == "BUNDLE_INVALID"
    big = [good, (_info("big.bin"), b"\0" * (51 * 1024 * 1024))]
    assert (await _publish(client, dev, _tar(big))).json()["error"]["code"] == "BUNDLE_INVALID"
    huge = await _publish(client, dev, b"\0" * (10 * 1024 * 1024 + 10))
    assert huge.status_code == 413


async def test_manifest_errors(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    await h.signup("dev@example.com", ["developer"])
    dev = await h.token("dev@example.com")
    bad = h.echo_manifest(slug="X", permissions={"tools": ["nope.tool"]})
    r = await _publish(client, dev, h.make_bundle(bad))
    assert r.status_code == 422 and r.json()["error"]["code"] == "MANIFEST_INVALID"
    codes = {e["code"] for e in r.json()["error"]["details"]["errors"]}
    assert {"MANIFEST_SCHEMA", "UNKNOWN_TOOL"} <= codes
    r = await _publish(client, dev, h.make_bundle(h.echo_manifest(internal=True)))
    errs = r.json()["error"]["details"]["errors"]
    assert errs[0]["code"] == "INTERNAL_NOT_ALLOWED"
    phase2 = h.echo_manifest(permissions={"tools": ["stripe.create_refund"]})
    r = await _publish(client, dev, h.make_bundle(phase2))
    assert r.json()["error"]["details"]["errors"][0]["code"] == "TOOL_NOT_AVAILABLE"


async def test_duplicate_version_and_ownership(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    await h.signup("dev@example.com", ["developer"])
    await h.signup("other@example.com", ["developer"])
    dev = await h.token("dev@example.com")
    other = await h.token("other@example.com")
    assert (await _publish(client, dev, h.make_bundle())).status_code == 202
    r = await _publish(client, dev, h.make_bundle())
    assert r.status_code == 409 and r.json()["error"]["code"] == "VERSION_EXISTS"
    r = await _publish(client, other, h.make_bundle(h.echo_manifest(version="0.2.0")))
    assert r.status_code == 403 and r.json()["error"]["code"] == "NOT_AGENT_OWNER"
    # another developer cannot read the versions
    vid = (await client.get("/api/v1/developer/agents", headers=dev)).json()["items"][0][
        "versions"
    ][0]["id"]
    assert (await client.get(f"/api/v1/developer/versions/{vid}", headers=other)).status_code == 404


async def test_admin_publishes_internal_agent_not_listed(client: httpx.AsyncClient, h, ctx) -> None:  # type: ignore[no-untyped-def]
    admin = await h.token(ctx.settings.bootstrap_admin_email, ctx.settings.bootstrap_admin_password)
    r = await _publish(client, admin, h.make_bundle(h.echo_manifest(internal=True)))
    assert r.status_code == 202
    h.mock_build()
    await h.run_jobs(["build_version"])
    agents = (await client.get("/api/v1/developer/agents", headers=admin)).json()["items"]
    assert agents[0]["listed"] is False and agents[0]["latest_version"] is not None
    r = await client.post(
        "/api/v1/developer/agents/echo/listing", json={"listed": True}, headers=admin
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "VERSION_NOT_AVAILABLE"


async def test_listing_toggle(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    await h.signup("dev@example.com", ["developer"])
    dev = await h.token("dev@example.com")
    await h.publish(dev)
    r = await client.post(
        "/api/v1/developer/agents/echo/listing", json={"listed": False}, headers=dev
    )
    assert r.json() == {"listed": False}
    r = await client.post(
        "/api/v1/developer/agents/echo/listing", json={"listed": True}, headers=dev
    )
    assert r.json() == {"listed": True}


async def test_job_runner_backoff_and_dead(ctx) -> None:  # type: ignore[no-untyped-def]
    calls = []

    async def boom(payload: dict) -> None:  # type: ignore[type-arg]
        calls.append(payload)
        raise RuntimeError("nope")

    async with ctx.sessionmaker() as s:
        await enqueue(s, "send_email", {"n": 1}, max_attempts=2)
        await s.commit()
    runner = JobRunner(ctx.sessionmaker, {"send_email": boom})
    assert await runner.drain() == 1
    async with ctx.sessionmaker() as s:
        job = (await s.execute(select(m.Job))).scalar_one()
        assert job.state == "queued" and job.attempts == 1 and "nope" in job.last_error
        delay = (job.run_at - utcnow()).total_seconds()
        assert 15 < delay <= 20  # 10 s * 2^1
        await s.execute(update(m.Job).values(run_at=utcnow() - timedelta(seconds=1)))
        await s.commit()
    assert await runner.drain() == 1
    async with ctx.sessionmaker() as s:
        job = (await s.execute(select(m.Job))).scalar_one()
        assert job.state == "dead" and job.attempts == 2
    assert len(calls) == 2


async def test_job_dedupe_and_concurrent_claims(ctx) -> None:  # type: ignore[no-untyped-def]
    import asyncio

    async with ctx.sessionmaker() as s:
        for i in range(20):
            await enqueue(s, "send_email", {"i": i}, dedupe_key=f"k{i}")
        await enqueue(s, "send_email", {"i": 0}, dedupe_key="k0")  # ignored
        await s.commit()
    seen: list[int] = []

    async def handler(payload: dict) -> None:  # type: ignore[type-arg]
        seen.append(payload["i"])
        await asyncio.sleep(0.01)

    r1 = JobRunner(ctx.sessionmaker, {"send_email": handler})
    r2 = JobRunner(ctx.sessionmaker, {"send_email": handler})
    await asyncio.gather(r1.drain(), r2.drain())
    assert sorted(seen) == list(range(20))  # every job exactly once


async def test_lease_loss_cancels_handler(ctx) -> None:  # type: ignore[no-untyped-def]
    import asyncio

    started = asyncio.Event()

    async def slow(payload: dict) -> None:  # type: ignore[type-arg]
        started.set()
        await asyncio.sleep(30)

    async with ctx.sessionmaker() as s:
        await enqueue(s, "send_email", {})
        await s.commit()
    runner = JobRunner(ctx.sessionmaker, {"send_email": slow}, renew_s=0.05)  # type: ignore[arg-type]
    job = await runner.claim()
    assert job is not None
    task = asyncio.create_task(runner.run_one(job))
    await started.wait()
    async with ctx.sessionmaker() as s:  # someone else took the job over
        await s.execute(update(m.Job).values(locked_by="other-worker"))
        await s.commit()
    await asyncio.wait_for(task, 5)
    async with ctx.sessionmaker() as s:
        assert (await s.execute(select(m.Job.locked_by))).scalar_one() == "other-worker"
