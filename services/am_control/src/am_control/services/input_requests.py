"""Input requests: create/reopen (internal), answer (public), expire (docs/plan/04 §2.6, §3.2)."""

import uuid
from datetime import timedelta
from typing import Any

from am_common.errors import ApiError
from am_contracts.control_internal import InputRequestCreate
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m
from am_control.services.core import audit, enqueue, iso, platform_event, utcnow
from am_control.services.installations import schema_errors
from am_control.services.runs import TERMINAL, lock_run, transition


async def open_count(session: AsyncSession, run_id: uuid.UUID) -> int:
    return int(
        (
            await session.execute(
                select(func.count())
                .select_from(m.InputRequest)
                .where(m.InputRequest.run_id == run_id, m.InputRequest.state == "open")
            )
        ).scalar_one()
    )


def answer_summary(answer: dict[str, Any]) -> str:
    choice = answer.get("choice")
    return str(choice) if isinstance(choice, str) else "answered"


async def create_or_reopen(
    session: AsyncSession, run_id: uuid.UUID, body: InputRequestCreate, *, public_base_url: str
) -> tuple[m.InputRequest, bool]:
    run = await lock_run(session, run_id)
    if run is None:
        raise ApiError(404, "NOT_FOUND", "Run not found")
    if body.attempt != run.current_attempt:
        raise ApiError(409, "ATTEMPT_SUPERSEDED", "This attempt is no longer current")
    if run.state in TERMINAL or run.state == "cancelling":
        raise ApiError(409, "RUN_CANCELLED", "The run is cancelled or finished")
    try:
        Draft202012Validator.check_schema(body.schema_)
        if body.schema_.get("type", "object") != "object":
            raise SchemaError("top-level type must be object")
    except SchemaError as exc:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "schema is not a valid JSON Schema object",
            {"errors": [{"path": "/schema", "message": str(exc.message)}]},
        ) from exc
    version = await session.get(m.AgentVersion, run.agent_version_id)
    assert version is not None
    max_wait = int(((version.manifest.get("resources") or {}).get("max_input_wait_s")) or 86400)
    now = utcnow()
    deadline = now + timedelta(seconds=max(1, min(body.timeout_s, max_wait)))
    existing = (
        await session.execute(
            select(m.InputRequest)
            .where(m.InputRequest.run_id == run_id, m.InputRequest.key == body.key)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if existing is not None and existing.state != "cancelled":
        return existing, False
    if existing is not None:  # reopen after a crashed attempt
        existing.state = "open"
        existing.deadline_at = deadline
        existing.attempt_created = body.attempt
        existing.answer = None
        existing.answered_at = None
        existing.answered_by_user_id = None
        req = existing
    else:
        inst = await session.get(m.Installation, run.installation_id)
        assert inst is not None
        req = m.InputRequest(
            id=uuid.uuid4(),
            run_id=run.id,
            tenant_id=run.tenant_id,
            installation_id=run.installation_id,
            attempt_created=body.attempt,
            kind=body.kind.value,
            key=body.key,
            title=body.title,
            prompt=body.prompt,
            schema=body.schema_,
            preview=body.preview,
            consequence=body.consequence,
            state="open",
            deadline_at=deadline,
        )
        session.add(req)
    await session.flush()
    if run.state == "running":
        await transition(
            session, run, "waiting_input", reason="input_requested", actor=("system", "broker")
        )
    await platform_event(
        session,
        run.id,
        "input_requested",
        {"input_request_id": str(req.id), "key": req.key, "kind": req.kind, "title": req.title},
        attempt=body.attempt,
    )
    await audit(
        session,
        action="input_request.create",
        actor_type="agent",
        actor_id=str(run.id),
        target_type="input_request",
        target_id=str(req.id),
        tenant_id=run.tenant_id,
        run_id=run.id,
        details={"kind": req.kind, "key": req.key},
    )
    await _enqueue_approval_email(session, run, req, public_base_url)
    return req, True


async def _enqueue_approval_email(
    session: AsyncSession, run: m.Run, req: m.InputRequest, public_base_url: str
) -> None:
    inst = await session.get(m.Installation, run.installation_id)
    if inst is None or inst.purpose != "standard":
        return  # certification/evaluation tenants are answered automatically
    agent = await session.get(m.Agent, inst.agent_id)
    users = (
        (
            await session.execute(
                select(m.User).where(
                    m.User.tenant_id == run.tenant_id, m.User.disabled_at.is_(None)
                )
            )
        )
        .scalars()
        .all()
    )
    link = f"{public_base_url.rstrip('/')}/approvals/{req.id}"
    lines = [req.prompt[:500], ""]
    if req.consequence:
        lines += [f"Consequence: {req.consequence}", ""]
    lines += [f"Review and answer: {link}", f"Deadline: {iso(req.deadline_at)}"]
    subject = f"Action needed: {agent.name if agent else 'agent'} — {req.title}"
    for user in users:
        await enqueue(
            session,
            "send_email",
            {"to": user.email, "subject": subject, "text": "\n".join(lines)},
            dedupe_key=f"email:{req.id}:{req.attempt_created}:{user.id}",
        )


async def answer_request(
    session: AsyncSession,
    request_id: uuid.UUID,
    answer: dict[str, Any],
    *,
    user_id: uuid.UUID | None,
) -> m.InputRequest:
    req = (
        await session.execute(
            select(m.InputRequest).where(m.InputRequest.id == request_id).with_for_update()
        )
    ).scalar_one_or_none()
    if req is None:
        raise ApiError(404, "NOT_FOUND", "Input request not found")
    if req.state != "open":
        raise ApiError(409, "NOT_OPEN", f"This request is {req.state}")
    errors = schema_errors(req.schema, answer)
    if errors:
        raise ApiError(
            422, "ANSWER_INVALID", "Answer does not match the request schema", {"errors": errors}
        )
    run = await lock_run(session, req.run_id)
    assert run is not None
    req.state = "answered"
    req.answer = answer
    req.answered_at = utcnow()
    req.answered_by_user_id = user_id
    await session.flush()
    await platform_event(
        session,
        run.id,
        "input_answered",
        {"input_request_id": str(req.id), "key": req.key, "summary": answer_summary(answer)},
        attempt=run.current_attempt or None,
    )
    await audit(
        session,
        action="input_request.answer",
        actor_type="user" if user_id else "system",
        actor_id=str(user_id) if user_id else "worker",
        target_type="input_request",
        target_id=str(req.id),
        tenant_id=req.tenant_id,
        run_id=run.id,
    )
    if run.state == "waiting_input" and await open_count(session, run.id) == 0:
        await transition(
            session,
            run,
            "running",
            reason="input_answered",
            actor=("user", str(user_id)) if user_id else ("system", "worker"),
        )
    return req


async def expire_request(session: AsyncSession, req: m.InputRequest) -> None:
    run = await lock_run(session, req.run_id)
    assert run is not None
    req.state = "expired"
    await session.flush()
    await platform_event(
        session,
        run.id,
        "input_expired",
        {"input_request_id": str(req.id), "key": req.key},
        attempt=run.current_attempt or None,
    )
    await audit(
        session,
        action="input_request.expire",
        actor_type="system",
        actor_id="worker",
        target_type="input_request",
        target_id=str(req.id),
        tenant_id=req.tenant_id,
        run_id=run.id,
    )
    if run.state == "waiting_input" and await open_count(session, run.id) == 0:
        await transition(session, run, "running", reason="input_expired")
