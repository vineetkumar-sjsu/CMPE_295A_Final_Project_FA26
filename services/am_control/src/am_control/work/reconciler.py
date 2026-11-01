"""Reconciler (docs/plan/04 §4.2), every 2 s. Safe with several workers: each fix re-checks the
row under a lock inside its own short transaction, and runtime calls never happen inside one."""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m
from am_control.deps import AppContext
from am_control.services.clients import UpstreamError
from am_control.services.core import audit, utcnow
from am_control.services.input_requests import expire_request
from am_control.services.runs import (
    TERMINAL,
    cancel_open_input_requests,
    finish_attempt,
    finish_attempt_and_maybe_retry,
    get_attempt,
    lock_run,
    transition,
)

log = structlog.get_logger()
STOP_MARK = "STOP_REQUESTED"


@dataclass
class Reconciler:
    c: AppContext
    _exit_seen: dict[str, datetime] = field(default_factory=dict)

    @property
    def s(self) -> Any:
        return self.c.settings

    async def tick(self) -> None:
        for step in (
            self.prepare_timeouts,
            self.heartbeat_losses,
            self.container_exits,
            self.active_timeouts,
            self.expire_inputs,
            self.cancelling_runs,
            self.expired_job_leases,
            self.stale_reservations,
            self.wall_timeouts,
        ):
            try:
                await step()
            except Exception:
                log.exception("reconciler.step_failed", step=step.__name__)

    # -- helpers ------------------------------------------------------------------------------

    async def _stop(self, ref: str | None) -> None:
        if not ref:
            return
        try:
            await self.c.clients.runtime.stop_container(ref, grace_s=10)
        except UpstreamError as exc:
            log.warning("reconciler.stop_failed", ref=ref, error=str(exc))

    async def _finish(
        self,
        run_id: uuid.UUID,
        attempt: int,
        outcome: str,
        code: str,
        retryable: bool,
        *,
        fail_run: bool = False,
        exit_code: int | None = None,
        oom_killed: bool | None = None,
        expect_attempt_states: tuple[str, ...] = ("preparing", "running"),
    ) -> bool:
        async with self.c.sessionmaker() as session:
            run = await lock_run(session, run_id)
            att = await get_attempt(session, run_id, attempt)
            if (
                run is None
                or att is None
                or att.state not in expect_attempt_states
                or run.current_attempt != attempt
                or run.state in TERMINAL
            ):
                await session.rollback()
                return False
            if fail_run and run.state != "cancelling":
                await finish_attempt(
                    session, run, att, outcome, code, exit_code=exit_code, oom_killed=oom_killed
                )
                await transition(
                    session,
                    run,
                    "failed",
                    reason=code,
                    extra={"error_code": code, "error_message": code, "error_retryable": False},
                )
                if att.container_ref:
                    from am_control.services.core import enqueue

                    await enqueue(
                        session,
                        "cleanup_container",
                        {"container_ref": att.container_ref},
                        dedupe_key=f"cleanup:{att.container_ref}",
                    )
            else:
                await finish_attempt_and_maybe_retry(
                    session,
                    run,
                    att,
                    outcome,
                    code,
                    retryable,
                    exit_code=exit_code,
                    oom_killed=oom_killed,
                )
            await session.commit()
            return True

    async def _rows(self, stmt: Any) -> list[Any]:
        async with self.c.sessionmaker() as session:
            return list((await session.execute(stmt)).all())

    # -- 1. prepare timeout -------------------------------------------------------------------

    async def prepare_timeouts(self) -> None:
        cutoff = utcnow() - timedelta(seconds=self.s.prepare_timeout_s)
        rows = await self._rows(
            select(m.RunAttempt.run_id, m.RunAttempt.attempt, m.RunAttempt.container_ref)
            .join(m.Run, m.Run.id == m.RunAttempt.run_id)
            .where(
                m.RunAttempt.state == "preparing",
                m.RunAttempt.created_at < cutoff,
                m.Run.state == "preparing",
            )
        )
        for run_id, attempt, ref in rows:
            await self._stop(ref)
            await self._finish(
                run_id,
                attempt,
                "lost",
                "PREPARE_TIMEOUT",
                True,
                expect_attempt_states=("preparing",),
            )

    # -- 2. heartbeat loss --------------------------------------------------------------------

    async def heartbeat_losses(self) -> None:
        cutoff = utcnow() - timedelta(seconds=self.s.heartbeat_timeout_s)
        rows = await self._rows(
            select(m.RunAttempt.run_id, m.RunAttempt.attempt, m.RunAttempt.container_ref)
            .join(m.Run, m.Run.id == m.RunAttempt.run_id)
            .where(
                m.RunAttempt.state == "running",
                m.RunAttempt.last_heartbeat_at < cutoff,
                m.Run.state.in_(["running", "waiting_input"]),
            )
        )
        for run_id, attempt, ref in rows:
            await self._stop(ref)
            await self._finish(
                run_id, attempt, "lost", "HEARTBEAT_LOST", True, expect_attempt_states=("running",)
            )

    # -- 3. container exits without a result ---------------------------------------------------

    async def container_exits(self) -> None:
        rows = await self._rows(
            select(m.RunAttempt.run_id, m.RunAttempt.attempt, m.RunAttempt.container_ref)
            .join(m.Run, m.Run.id == m.RunAttempt.run_id)
            .where(
                m.RunAttempt.state != "finished",
                m.RunAttempt.container_ref.is_not(None),
                m.Run.state.in_(["preparing", "running", "waiting_input"]),
            )
        )
        now = utcnow()
        live = set()
        for run_id, attempt, ref in rows:
            live.add(ref)
            try:
                st = await self.c.clients.runtime.get_container(ref)
            except UpstreamError:
                continue
            state = st.get("state")
            if state not in ("exited", "missing"):
                self._exit_seen.pop(ref, None)
                continue
            first = self._exit_seen.setdefault(ref, now)
            if now - first < timedelta(seconds=self.s.exit_grace_s):
                continue  # grace for a result that is still in flight
            exit_code = st.get("exit_code")
            oom = bool(st.get("oom_killed"))
            if state == "missing":
                outcome, code = "crashed", "AGENT_EXITED"
            elif oom or exit_code == 137:
                outcome, code = "oom", "AGENT_OUT_OF_MEMORY"
            elif exit_code == 0:
                outcome, code = "crashed", "AGENT_EXITED_WITHOUT_RESULT"
            else:
                outcome, code = "crashed", "AGENT_EXITED"
            await self._finish(
                run_id,
                attempt,
                outcome,
                code,
                True,
                exit_code=exit_code,
                oom_killed=oom if state == "exited" else None,
            )
            self._exit_seen.pop(ref, None)
        for ref in list(self._exit_seen):
            if ref not in live:
                self._exit_seen.pop(ref, None)

    # -- 4. active timeout --------------------------------------------------------------------

    async def active_timeouts(self) -> None:
        now = utcnow()
        rows = await self._rows(
            select(
                m.Run.id,
                m.Run.current_attempt,
                m.Run.active_seconds_used,
                m.Run.running_since,
                m.AgentVersion.manifest,
            )
            .join(m.AgentVersion, m.AgentVersion.id == m.Run.agent_version_id)
            .where(m.Run.state == "running", m.Run.running_since.is_not(None))
        )
        for run_id, attempt, used, since, manifest in rows:
            limit = int(((manifest or {}).get("resources") or {}).get("active_timeout_s", 600))
            if used + (now - since).total_seconds() <= limit:
                continue
            ref = await self._ref(run_id, attempt)
            await self._stop(ref)
            await self._finish(
                run_id,
                attempt,
                "timeout",
                "ACTIVE_TIMEOUT",
                False,
                fail_run=True,
                expect_attempt_states=("running",),
            )

    async def _ref(self, run_id: uuid.UUID, attempt: int) -> str | None:
        rows = await self._rows(
            select(m.RunAttempt.container_ref).where(
                m.RunAttempt.run_id == run_id, m.RunAttempt.attempt == attempt
            )
        )
        return rows[0][0] if rows else None

    # -- 5. input deadlines -------------------------------------------------------------------

    async def expire_inputs(self) -> None:
        now = utcnow()
        async with self.c.sessionmaker() as session:
            reqs = (
                (
                    await session.execute(
                        select(m.InputRequest)
                        .where(m.InputRequest.state == "open", m.InputRequest.deadline_at < now)
                        .with_for_update(skip_locked=True)
                        .limit(100)
                    )
                )
                .scalars()
                .all()
            )
            for req in reqs:
                await expire_request(session, req)
            await session.commit()

    # -- 6. cancelling runs -------------------------------------------------------------------

    async def cancelling_runs(self) -> None:
        rows = await self._rows(
            select(m.Run.id, m.Run.current_attempt).where(m.Run.state == "cancelling")
        )
        for run_id, attempt_no in rows:
            att_rows = await self._rows(
                select(
                    m.RunAttempt.state, m.RunAttempt.container_ref, m.RunAttempt.error_code
                ).where(m.RunAttempt.run_id == run_id, m.RunAttempt.attempt == attempt_no)
            )
            gone = True
            if att_rows and att_rows[0][0] != "finished" and att_rows[0][1]:
                _state, ref, code = att_rows[0]
                try:
                    st = await self.c.clients.runtime.get_container(ref)
                    gone = st.get("state") in ("exited", "missing")
                except UpstreamError:
                    gone = False
                if not gone and code != STOP_MARK:
                    await self._stop(ref)
                    async with self.c.sessionmaker() as session:
                        await session.execute(
                            update(m.RunAttempt)
                            .where(
                                m.RunAttempt.run_id == run_id,
                                m.RunAttempt.attempt == attempt_no,
                                m.RunAttempt.state != "finished",
                            )
                            .values(error_code=STOP_MARK)
                        )
                        await session.commit()
            if gone:
                await self._cancel_now(run_id, attempt_no)

    async def _cancel_now(self, run_id: uuid.UUID, attempt_no: int) -> None:
        async with self.c.sessionmaker() as session:
            run = await lock_run(session, run_id)
            if run is None or run.state != "cancelling":
                await session.rollback()
                return
            att = await get_attempt(session, run_id, attempt_no) if attempt_no else None
            if att is not None and att.state != "finished":
                await finish_attempt(session, run, att, "cancelled", "RUN_CANCELLED")
            await cancel_open_input_requests(session, run_id)
            await transition(
                session,
                run,
                "cancelled",
                reason="cancel_requested",
                extra={
                    "error_code": "RUN_CANCELLED",
                    "error_message": "Run was cancelled",
                    "error_retryable": False,
                },
            )
            if att is not None and att.container_ref:
                from am_control.services.core import enqueue

                await enqueue(
                    session,
                    "cleanup_container",
                    {"container_ref": att.container_ref},
                    dedupe_key=f"cleanup:{att.container_ref}",
                )
            await session.commit()

    # -- 7. expired job leases ----------------------------------------------------------------

    async def expired_job_leases(self) -> None:
        async with self.c.sessionmaker() as session:
            await session.execute(
                update(m.Job)
                .where(m.Job.state == "running", m.Job.locked_until < utcnow())
                .values(state="queued", locked_by=None, locked_until=None)
            )
            await session.commit()

    # -- 8. stale reservations ----------------------------------------------------------------

    async def stale_reservations(self) -> None:
        cutoff = utcnow() - timedelta(seconds=self.s.reservation_timeout_s)
        async with self.c.sessionmaker() as session:
            res = await session.execute(
                update(m.ToolCall)
                .where(m.ToolCall.status == "reserved", m.ToolCall.created_at < cutoff)
                .values(status="in_doubt")
                .returning(m.ToolCall.id, m.ToolCall.tenant_id, m.ToolCall.run_id, m.ToolCall.tool)
            )
            for tc_id, tenant_id, run_id, tool in res.all():
                await audit(
                    session,
                    action="tool.call",
                    actor_type="system",
                    actor_id="worker",
                    target_type="tool",
                    target_id=tool,
                    tenant_id=tenant_id,
                    run_id=run_id,
                    outcome="error",
                    details={"tool_call_id": str(tc_id), "error_code": "RESERVATION_EXPIRED"},
                )
            await session.commit()

    # -- 9. wall-clock limit ------------------------------------------------------------------

    async def wall_timeouts(self) -> None:
        cutoff = utcnow() - timedelta(seconds=self.s.run_max_wall_s)
        rows = await self._rows(
            select(m.Run.id, m.Run.current_attempt, m.Run.state).where(
                m.Run.state.not_in(list(TERMINAL)), m.Run.created_at < cutoff
            )
        )
        for run_id, attempt_no, _state in rows:
            ref = await self._ref(run_id, attempt_no) if attempt_no else None
            await self._stop(ref)
            async with self.c.sessionmaker() as session:
                run = await lock_run(session, run_id)
                if run is None or run.state in TERMINAL:
                    await session.rollback()
                    continue
                att = await get_attempt(session, run_id, attempt_no) if attempt_no else None
                if att is not None:
                    await finish_attempt(session, run, att, "timeout", "WALL_TIMEOUT")
                await transition(
                    session,
                    run,
                    "failed",
                    reason="WALL_TIMEOUT",
                    extra={
                        "error_code": "WALL_TIMEOUT",
                        "error_message": "Run exceeded the 48 h limit",
                        "error_retryable": False,
                    },
                )
                await session.commit()


async def leader_lock(session: AsyncSession, key: int) -> bool:
    return bool(
        (await session.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": key})).scalar()
    )
