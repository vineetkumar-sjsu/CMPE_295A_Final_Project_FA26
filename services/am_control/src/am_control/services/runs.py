"""Run state machine (docs/plan/01 §7.1-7.2, 04 §2.5, §4.2 retry rule)."""

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from am_control.db import models as m
from am_control.services.core import audit, enqueue, platform_event, utcnow

TERMINAL = frozenset({"succeeded", "failed", "cancelled"})
ACTIVE = frozenset({"preparing", "running", "waiting_input", "cancelling"})
RETRY_DELAYS_S = (5, 30)
RETRYABLE_OUTCOMES = frozenset({"lost", "crashed", "oom"})


def container_ref(run_id: uuid.UUID | str, attempt: int) -> str:
    return f"am-run-{run_id}-{attempt}"


async def lock_run(session: AsyncSession, run_id: uuid.UUID) -> m.Run | None:
    res = await session.execute(
        select(m.Run)
        .where(m.Run.id == run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return res.scalar_one_or_none()


async def transition(
    session: AsyncSession,
    run: m.Run,
    to: str,
    *,
    reason: str | None = None,
    extra: dict[str, Any] | None = None,
    actor: tuple[str, str] = ("system", "worker"),
    now: datetime | None = None,
) -> bool:
    """Optimistic transition: UPDATE ... WHERE state = <current>. Emits state_changed + audit."""
    now = now or utcnow()
    frm = run.state
    values: dict[str, Any] = {"state": to, **(extra or {})}
    if frm == "running" and to != "running" and run.running_since is not None:
        used = int((now - run.running_since).total_seconds())
        values["active_seconds_used"] = run.active_seconds_used + max(0, used)
        values["running_since"] = None
    if to == "running" and frm != "running":
        values["running_since"] = now
        if run.started_at is None:
            values["started_at"] = now
    if to in TERMINAL:
        values["finished_at"] = now
    res = await session.execute(
        update(m.Run).where(m.Run.id == run.id, m.Run.state == frm).values(**values)
    )
    if res.rowcount != 1:  # type: ignore[attr-defined]
        return False
    for key, value in values.items():
        set_committed_value(run, key, value)
    await platform_event(
        session,
        run.id,
        "state_changed",
        {"from": frm, "to": to, "reason": reason},
        attempt=run.current_attempt or None,
    )
    await audit(
        session,
        action="run.state_changed",
        actor_type=actor[0],
        actor_id=actor[1],
        target_type="run",
        target_id=str(run.id),
        tenant_id=run.tenant_id,
        run_id=run.id,
        details={"from": frm, "to": to, "reason": reason},
    )
    return True


async def create_run(
    session: AsyncSession,
    *,
    installation: m.Installation,
    trigger: str,
    input: dict[str, Any] | None,
    max_attempts: int,
    user_id: uuid.UUID | None = None,
    trigger_ref: str | None = None,
    actor: tuple[str, str] = ("system", "worker"),
) -> m.Run:
    """04 §2.5 run creation: run + dispatch job + state_changed event + audit, one transaction."""
    run = m.Run(
        id=uuid.uuid4(),
        tenant_id=installation.tenant_id,
        installation_id=installation.id,
        agent_version_id=installation.agent_version_id,
        trigger=trigger,
        trigger_ref=trigger_ref,
        input=input,
        state="queued",
        current_attempt=0,
        max_attempts=max_attempts,
        active_seconds_used=0,
        event_seq=0,
        created_by_user_id=user_id,
    )
    session.add(run)
    await session.flush()
    await enqueue(
        session, "dispatch_run", {"run_id": str(run.id)}, dedupe_key=f"dispatch:{run.id}:1"
    )
    await platform_event(
        session, run.id, "state_changed", {"from": None, "to": "queued", "reason": trigger}
    )
    await audit(
        session,
        action="run.create",
        actor_type=actor[0],
        actor_id=actor[1],
        target_type="run",
        target_id=str(run.id),
        tenant_id=run.tenant_id,
        run_id=run.id,
        details={"installation_id": str(installation.id), "trigger": trigger},
    )
    return run


async def cancel_open_input_requests(session: AsyncSession, run_id: uuid.UUID) -> None:
    res = await session.execute(
        update(m.InputRequest)
        .where(m.InputRequest.run_id == run_id, m.InputRequest.state == "open")
        .values(state="cancelled")
        .returning(m.InputRequest.id, m.InputRequest.key)
    )
    for rid, key in res.all():
        await platform_event(
            session, run_id, "input_cancelled", {"input_request_id": str(rid), "key": key}
        )


async def get_attempt(
    session: AsyncSession, run_id: uuid.UUID, attempt: int
) -> m.RunAttempt | None:
    res = await session.execute(
        select(m.RunAttempt)
        .where(m.RunAttempt.run_id == run_id, m.RunAttempt.attempt == attempt)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return res.scalar_one_or_none()


async def finish_attempt(
    session: AsyncSession,
    run: m.Run,
    att: m.RunAttempt,
    outcome: str,
    error_code: str | None,
    *,
    now: datetime | None = None,
    exit_code: int | None = None,
    oom_killed: bool | None = None,
) -> bool:
    """Mark an attempt finished (once). Cancels its open input requests."""
    now = now or utcnow()
    if att.state == "finished":
        return False
    att.state = "finished"
    att.outcome = outcome
    att.finished_at = now
    if error_code is not None:
        att.error_code = error_code
    if exit_code is not None:
        att.exit_code = exit_code
    if oom_killed is not None:
        att.oom_killed = oom_killed
    await session.flush()
    await platform_event(
        session,
        run.id,
        "attempt_finished",
        {"attempt": att.attempt, "outcome": outcome, "error_code": error_code},
        attempt=att.attempt,
    )
    await cancel_open_input_requests(session, run.id)
    return True


async def finish_attempt_and_maybe_retry(
    session: AsyncSession,
    run: m.Run,
    att: m.RunAttempt,
    outcome: str,
    error_code: str | None,
    retryable: bool,
    *,
    error_message: str | None = None,
    now: datetime | None = None,
    exit_code: int | None = None,
    oom_killed: bool | None = None,
    cleanup_delay_s: int = 0,
    actor: tuple[str, str] = ("system", "worker"),
) -> None:
    """The single retry rule of 04 §4.2."""
    now = now or utcnow()
    await finish_attempt(
        session, run, att, outcome, error_code, now=now, exit_code=exit_code, oom_killed=oom_killed
    )
    if run.state == "cancelling":
        await transition(
            session,
            run,
            "cancelled",
            reason="cancel_requested",
            now=now,
            actor=actor,
            extra={
                "error_code": "RUN_CANCELLED",
                "error_message": "Run was cancelled",
                "error_retryable": False,
            },
        )
    elif run.state in TERMINAL:
        pass
    elif retryable and att.attempt < run.max_attempts:
        delay = RETRY_DELAYS_S[min(att.attempt - 1, len(RETRY_DELAYS_S) - 1)]
        next_at = now + timedelta(seconds=delay)
        await transition(
            session,
            run,
            "queued",
            reason=error_code,
            now=now,
            actor=actor,
            extra={"next_attempt_at": next_at},
        )
        await enqueue(
            session,
            "dispatch_run",
            {"run_id": str(run.id)},
            run_at=next_at,
            dedupe_key=f"dispatch:{run.id}:{att.attempt + 1}",
        )
    else:
        await transition(
            session,
            run,
            "failed",
            reason=error_code,
            now=now,
            actor=actor,
            extra={
                "error_code": error_code,
                "error_message": error_message or error_code,
                "error_retryable": retryable,
            },
        )
    if att.container_ref:
        await enqueue(
            session,
            "cleanup_container",
            {"container_ref": att.container_ref},
            run_at=now + timedelta(seconds=cleanup_delay_s),
            dedupe_key=f"cleanup:{att.container_ref}",
        )


async def request_cancel(
    session: AsyncSession, run: m.Run, *, actor: tuple[str, str], reason: str = "cancel"
) -> None:
    """01 §6.6: queued → cancelled now; otherwise cancelling (reconciler finishes it)."""
    now = utcnow()
    if run.state == "queued":
        await transition(
            session,
            run,
            "cancelled",
            reason=reason,
            actor=actor,
            now=now,
            extra={
                "cancel_requested_at": now,
                "error_code": "RUN_CANCELLED",
                "error_message": "Run was cancelled",
                "error_retryable": False,
            },
        )
        await cancel_open_input_requests(session, run.id)
    elif run.state in ("preparing", "running", "waiting_input"):
        await transition(
            session,
            run,
            "cancelling",
            reason=reason,
            actor=actor,
            now=now,
            extra={"cancel_requested_at": now},
        )
