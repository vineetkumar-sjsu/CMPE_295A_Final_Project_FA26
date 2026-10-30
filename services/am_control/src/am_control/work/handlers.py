"""Job handlers (docs/plan/04 §4.1). Every handler is idempotent and resumable."""

import asyncio
import smtplib
import uuid
from email.message import EmailMessage
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m
from am_control.deps import AppContext
from am_control.services import knowledge as knowledge_svc
from am_control.services.clients import UpstreamError
from am_control.services.core import audit, enqueue, utcnow
from am_control.services.listing import refresh_listing
from am_control.services.runs import (
    container_ref,
    finish_attempt_and_maybe_retry,
    get_attempt,
    lock_run,
    transition,
)
from am_control.work.runner import Handler, JobRetry

log = structlog.get_logger()


# ---------------------------------------------------------------- build_version


async def _mark_built(
    session: AsyncSession, c: AppContext, version: m.AgentVersion, build: dict[str, Any]
) -> None:
    version.build_state = "built"
    version.image_ref = build.get("image_ref")
    version.image_digest = build.get("image_digest")
    version.build_log_tail = build.get("log_tail")
    version.build_error = None
    agent = await session.get(m.Agent, version.agent_id)
    assert agent is not None
    await audit(
        session,
        action="agent.version_built",
        actor_type="system",
        actor_id="worker",
        target_type="agent_version",
        target_id=str(version.id),
        tenant_id=agent.publisher_tenant_id,
    )
    now = utcnow()
    if c.settings.platform_phase >= 2 and not version.internal:
        version.cert_state = "pending"
        await enqueue(
            session,
            "certify_version",
            {"version_id": str(version.id)},
            dedupe_key=f"certify:{version.id}",
            max_attempts=3,
        )
        await enqueue(
            session,
            "embed_agent_version",
            {"version_id": str(version.id)},
            dedupe_key=f"embed:{version.id}",
        )
        await session.flush()
        return
    version.cert_state = "not_required"
    version.published_at = now
    await session.flush()
    was_listed = agent.listed
    await refresh_listing(
        session, agent, phase=c.settings.platform_phase, force_list=not version.internal
    )
    if agent.listed and not was_listed:
        await audit(
            session,
            action="agent.listed",
            actor_type="system",
            actor_id="worker",
            target_type="agent",
            target_id=str(agent.id),
            tenant_id=agent.publisher_tenant_id,
        )


async def build_version(c: AppContext, payload: dict[str, Any]) -> None:
    version_id = uuid.UUID(payload["version_id"])
    async with c.sessionmaker() as session:
        row = (
            await session.execute(
                select(m.AgentVersion, m.Agent)
                .join(m.Agent, m.Agent.id == m.AgentVersion.agent_id)
                .where(m.AgentVersion.id == version_id)
            )
        ).first()
        if row is None:
            return
        version, agent = row
        if version.build_state in ("built", "failed"):
            return
        version.build_state = "building"
        await session.commit()
        req = {
            "version_id": str(version.id),
            "agent_slug": agent.slug,
            "version": version.version,
            "bundle_path": version.bundle_path,
            "entrypoint_module": version.manifest.get("entrypoint_module"),
        }
    try:
        created = await c.clients.runtime.create_build(req)
    except UpstreamError as exc:
        if exc.status is not None and 400 <= exc.status < 500:
            await _build_failed(c, version_id, f"{exc.code}: {exc.message}", None)
            return
        raise
    build_id = str(created["build_id"])
    async with c.sessionmaker() as session:
        v = await session.get(m.AgentVersion, version_id)
        assert v is not None
        v.build_id = build_id
        await session.commit()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + c.settings.build_timeout_s
    while True:
        build = await c.clients.runtime.get_build(build_id)
        if build.get("state") == "succeeded":
            async with c.sessionmaker() as session:
                v = await session.get(m.AgentVersion, version_id, with_for_update=True)
                assert v is not None
                if v.build_state == "building":
                    await _mark_built(session, c, v, build)
                await session.commit()
            return
        if build.get("state") == "failed":
            await _build_failed(
                c, version_id, build.get("error") or "build failed", build.get("log_tail")
            )
            return
        if loop.time() > deadline:
            await _build_failed(
                c, version_id, "build timed out after 15 minutes", build.get("log_tail")
            )
            return
        await asyncio.sleep(c.settings.build_poll_s)


async def _build_failed(
    c: AppContext, version_id: uuid.UUID, error: str, log_tail: str | None
) -> None:
    async with c.sessionmaker() as session:
        v = await session.get(m.AgentVersion, version_id, with_for_update=True)
        assert v is not None
        v.build_state = "failed"
        v.build_error = error[:2000]
        v.build_log_tail = log_tail
        agent = await session.get(m.Agent, v.agent_id)
        await audit(
            session,
            action="agent.version_build_failed",
            actor_type="system",
            actor_id="worker",
            target_type="agent_version",
            target_id=str(v.id),
            tenant_id=agent.publisher_tenant_id if agent else None,
        )
        await session.commit()


# ---------------------------------------------------------------- dispatch_run


async def dispatch_run(c: AppContext, payload: dict[str, Any]) -> None:
    run_id = uuid.UUID(payload["run_id"])
    # Transaction 1: claim the run; commit before any HTTP call.
    async with c.sessionmaker() as session:
        run = await lock_run(session, run_id)
        if run is None or run.state != "queued":
            return
        inst = await session.get(m.Installation, run.installation_id)
        version = await session.get(m.AgentVersion, run.agent_version_id)
        assert inst is not None and version is not None
        agent = await session.get(m.Agent, version.agent_id)
        assert agent is not None
        if not inst.enabled:
            await transition(
                session,
                run,
                "cancelled",
                reason="installation_disabled",
                extra={
                    "error_code": "RUN_CANCELLED",
                    "error_message": "Installation is paused",
                    "error_retryable": False,
                },
            )
            await session.commit()
            return
        attempt = run.current_attempt + 1
        ref = container_ref(run.id, attempt)
        run.current_attempt = attempt
        session.add(
            m.RunAttempt(run_id=run.id, attempt=attempt, state="preparing", container_ref=ref)
        )
        await session.flush()
        await transition(session, run, "preparing", reason=f"attempt {attempt}")
        await session.commit()
        caps = sorted(set(inst.approved_permissions) & set(version.capabilities))
        res = version.manifest.get("resources") or {}
        age = (utcnow() - run.created_at).total_seconds()
        token_req = {
            "run_id": str(run.id),
            "attempt": attempt,
            "tenant_id": str(run.tenant_id),
            "installation_id": str(inst.id),
            "agent_version_id": str(version.id),
            "agent_slug": agent.slug,
            "mode": inst.mode,
            "capabilities": caps,
            "ttl_s": 7200,
        }
        image_ref = version.image_ref
        resources = {
            "cpu": float(res.get("cpu", 0.5)),
            "memory_mb": int(res.get("memory_mb", 512)),
            "pids": 256,
        }
        deadline_s = max(60, int(c.settings.run_max_wall_s - age))
    try:
        if run.trigger == "certification":
            await _register_cert_rules(c, run_id)
        if not image_ref:
            raise UpstreamError("runtime", 422, "IMAGE_NOT_FOUND", "version has no image")
        token = await c.clients.broker.mint_run_token(token_req)
        await c.clients.runtime.create_container(
            {
                "run_id": str(run_id),
                "attempt": attempt,
                "image_ref": image_ref,
                "env": {
                    "PLATFORM_BROKER_URL": c.settings.broker_url_for_agents,
                    "PLATFORM_RUN_TOKEN": token["token"],
                    "PLATFORM_RUN_ID": str(run_id),
                    "PLATFORM_ATTEMPT": str(attempt),
                },
                "resources": resources,
                "deadline_s": deadline_s,
            }
        )
    except UpstreamError as exc:
        log.warning("dispatch.container_start_failed", run_id=str(run_id), error=str(exc))
        async with c.sessionmaker() as session:
            run2 = await lock_run(session, run_id)
            att = await get_attempt(session, run_id, attempt)
            if run2 is not None and att is not None and att.state != "finished":
                await finish_attempt_and_maybe_retry(
                    session,
                    run2,
                    att,
                    "crashed",
                    "CONTAINER_START_FAILED",
                    True,
                    error_message=f"{exc.code or 'UPSTREAM_ERROR'}: {exc.message}"[:500],
                )
            await session.commit()


async def _register_cert_rules(c: AppContext, run_id: uuid.UUID) -> None:
    """Certification trials: per-run mock LLM rules from the scenario (06 §2.5)."""
    from am_control.work import certification

    rules = await certification.rules_for_run(c, run_id)
    if rules:
        await c.clients.llm.put_mock_rules(str(run_id), rules)


# ---------------------------------------------------------------- small jobs


async def cleanup_container(c: AppContext, payload: dict[str, Any]) -> None:
    await c.clients.runtime.delete_container(payload["container_ref"])


def _send_smtp(host: str, port: int, sender: str, to: str, subject: str, body: str) -> None:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP(host, port, timeout=10) as smtp:
        smtp.send_message(msg)


async def send_email(c: AppContext, payload: dict[str, Any]) -> None:
    s = c.settings
    try:
        await asyncio.to_thread(
            _send_smtp,
            s.smtp_host,
            s.smtp_port,
            s.mail_from,
            payload["to"],
            payload["subject"],
            payload["text"],
        )
    except OSError as exc:
        raise JobRetry(f"smtp: {exc}") from exc


async def embed_agent_version(c: AppContext, payload: dict[str, Any]) -> None:
    version_id = uuid.UUID(payload["version_id"])
    async with c.sessionmaker() as session:
        row = (
            await session.execute(
                select(m.AgentVersion, m.Agent)
                .join(m.Agent, m.Agent.id == m.AgentVersion.agent_id)
                .where(m.AgentVersion.id == version_id)
            )
        ).first()
        if row is None:
            return
        _, agent = row
        text = f"{agent.name}\n{agent.summary}\n{agent.description}"
    vector = (await c.clients.llm.embed([text[:8000]]))[0]
    async with c.sessionmaker() as session:
        v = await session.get(m.AgentVersion, version_id)
        assert v is not None
        v.search_embedding = vector
        await session.commit()


async def process_document(c: AppContext, payload: dict[str, Any]) -> None:
    async with c.sessionmaker() as session:
        await knowledge_svc.process_document(session, c, uuid.UUID(payload["document_id"]))


def build_handlers(c: AppContext) -> dict[str, Handler]:
    from am_control.work import certification

    def bind(fn: Any) -> Handler:
        async def handler(payload: dict[str, Any]) -> None:
            await fn(c, payload)

        return handler

    return {
        "build_version": bind(build_version),
        "dispatch_run": bind(dispatch_run),
        "cleanup_container": bind(cleanup_container),
        "send_email": bind(send_email),
        "embed_agent_version": bind(embed_agent_version),
        "process_document": bind(process_document),
        "certify_version": bind(certification.certify_version),
    }
