"""Hourly maintenance (docs/plan/04 §4, 03 §5): sessions, retention, stuck jobs."""

from datetime import timedelta

import structlog
from sqlalchemy import delete, update

from am_control.db import models as m
from am_control.deps import AppContext
from am_control.services.core import utcnow

log = structlog.get_logger()


async def run_maintenance(c: AppContext) -> dict[str, int]:
    now = utcnow()
    out: dict[str, int] = {}
    async with c.sessionmaker() as session:
        res = await session.execute(
            delete(m.Session).where(m.Session.expires_at < now - timedelta(days=7))
        )
        out["sessions"] = res.rowcount  # type: ignore[attr-defined]
        if c.settings.platform_phase >= 2:
            cutoff = now - timedelta(days=c.settings.retention_days)
            for name, model in (
                ("run_events", m.RunEvent),
                ("tool_calls", m.ToolCall),
                ("llm_usage", m.LlmUsage),
            ):
                res = await session.execute(delete(model).where(model.created_at < cutoff))
                out[name] = res.rowcount  # type: ignore[attr-defined]
        res = await session.execute(
            update(m.Job)
            .where(m.Job.state == "running", m.Job.locked_until < now)
            .values(state="queued", locked_by=None, locked_until=None)
        )
        out["stuck_jobs"] = res.rowcount  # type: ignore[attr-defined]
        await session.commit()
    log.info("maintenance.done", **out)
    return out
