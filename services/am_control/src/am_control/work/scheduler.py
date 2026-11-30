"""Schedules loop (docs/plan/01 §6.9), every 15 s. FOR UPDATE SKIP LOCKED → no double fire."""

from datetime import datetime

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m
from am_control.deps import AppContext
from am_control.routes.phase2 import next_fire
from am_control.services.core import utcnow
from am_control.services.runs import create_run

log = structlog.get_logger()


async def fire_due(c: AppContext, now: datetime | None = None) -> int:
    """Creates at most one run per due schedule (misfire policy: missed fires collapse)."""
    now = now or utcnow()
    fired = 0
    async with c.sessionmaker() as session:
        due = (
            (
                await session.execute(
                    select(m.Schedule)
                    .where(m.Schedule.enabled.is_(True), m.Schedule.next_run_at <= now)
                    .order_by(m.Schedule.next_run_at)
                    .limit(100)
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        for sched in due:
            fired += await _fire(session, c, sched, now)
        await session.commit()
    return fired


async def _fire(session: AsyncSession, c: AppContext, sched: m.Schedule, now: datetime) -> int:
    inst = await session.get(m.Installation, sched.installation_id)
    created = 0
    if inst is not None and inst.enabled and inst.deleted_at is None:
        run = await create_run(
            session,
            installation=inst,
            trigger="schedule",
            input=sched.input,
            max_attempts=c.settings.max_run_attempts,
            trigger_ref=str(sched.id),
            actor=("system", "scheduler"),
        )
        sched.last_run_id = run.id
        sched.last_run_at = now
        created = 1
    sched.next_run_at = next_fire(sched.cron, sched.timezone, now)
    sched.updated_at = now
    return created
