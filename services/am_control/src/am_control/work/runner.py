"""PostgreSQL job queue runner (docs/plan/04 §4, 01 §7.5).

Claims with FOR UPDATE SKIP LOCKED and a 60 s lease that a side task renews every 20 s. If the
renewal finds the row no longer locked by this worker the handler is cancelled. Retries back off
`10 s * 2^attempts`; after `max_attempts` the job is `dead`.
"""

import asyncio
import contextlib
import os
import socket
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import structlog
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from am_control.db import models as m
from am_control.services.core import utcnow

log = structlog.get_logger()

Handler = Callable[[dict[str, Any]], Coroutine[Any, Any, None]]

_CLAIM = text("""
UPDATE jobs SET state = 'running', locked_by = :worker,
       locked_until = now() + make_interval(secs => :lease), attempts = attempts + 1,
       updated_at = now()
 WHERE id = (SELECT id FROM jobs
              WHERE state = 'queued' AND run_at <= now() AND (:types_all OR type = ANY(:types))
              ORDER BY priority DESC, run_at, id
              LIMIT 1 FOR UPDATE SKIP LOCKED)
RETURNING id, type, payload, attempts, max_attempts
""")


class JobRetry(Exception):
    """Raise from a handler to retry later without counting as an error log."""


@dataclass
class ClaimedJob:
    id: int
    type: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int


@dataclass
class JobRunner:
    sessionmaker: async_sessionmaker[AsyncSession]
    handlers: dict[str, Handler]
    concurrency: int = 8
    lease_s: int = 60
    renew_s: int = 20
    idle_sleep_s: float = 0.5
    worker_id: str = field(
        default_factory=lambda: f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
    )
    types: list[str] | None = None  # restrict to these job types (tests)

    async def claim(self) -> ClaimedJob | None:
        async with self.sessionmaker() as session:
            row = (
                await session.execute(
                    _CLAIM,
                    {
                        "worker": self.worker_id,
                        "lease": self.lease_s,
                        "types_all": self.types is None,
                        "types": self.types or [],
                    },
                )
            ).first()
            await session.commit()
        if row is None:
            return None
        return ClaimedJob(
            id=row.id,
            type=row.type,
            payload=row.payload,
            attempts=row.attempts,
            max_attempts=row.max_attempts,
        )

    async def _renew(self, job: ClaimedJob, task: asyncio.Task[None]) -> None:
        while True:
            await asyncio.sleep(self.renew_s)
            async with self.sessionmaker() as session:
                res = await session.execute(
                    update(m.Job)
                    .where(
                        m.Job.id == job.id,
                        m.Job.locked_by == self.worker_id,
                        m.Job.state == "running",
                    )
                    .values(locked_until=utcnow() + timedelta(seconds=self.lease_s))
                )
                await session.commit()
            if res.rowcount != 1:  # type: ignore[attr-defined]
                log.warning("job.lease_lost", job_id=job.id, type=job.type)
                task.cancel()
                return

    async def _finish(self, job: ClaimedJob, error: str | None) -> None:
        async with self.sessionmaker() as session:
            base = update(m.Job).where(m.Job.id == job.id, m.Job.locked_by == self.worker_id)
            if error is None:
                values: dict[str, Any] = {"state": "done", "locked_by": None, "locked_until": None}
            elif job.attempts >= job.max_attempts:
                values = {
                    "state": "dead",
                    "locked_by": None,
                    "locked_until": None,
                    "last_error": error[:2000],
                }
            else:
                delay = 10 * (2**job.attempts)
                values = {
                    "state": "queued",
                    "locked_by": None,
                    "locked_until": None,
                    "last_error": error[:2000],
                    "run_at": utcnow() + timedelta(seconds=delay),
                }
            await session.execute(base.values(**values))
            await session.commit()

    async def run_one(self, job: ClaimedJob) -> None:
        handler = self.handlers.get(job.type)
        if handler is None:
            await self._finish(job, f"no handler for job type {job.type}")
            return
        structlog.contextvars.bind_contextvars(job_id=job.id, job_type=job.type)
        task: asyncio.Task[None] = asyncio.create_task(handler(job.payload))
        renewer = asyncio.create_task(self._renew(job, task))
        error: str | None = None
        try:
            await task
        except asyncio.CancelledError:
            if not task.cancelled():
                raise
            log.warning("job.cancelled", job_id=job.id)
            return  # lease lost: another worker owns it now
        except JobRetry as exc:
            error = str(exc) or "retry requested"
        except Exception as exc:
            log.exception("job.failed", job_id=job.id, type=job.type)
            error = f"{type(exc).__name__}: {exc}"
        finally:
            renewer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await renewer
            structlog.contextvars.unbind_contextvars("job_id", "job_type")
        await self._finish(job, error)

    async def drain(self, max_jobs: int = 1000) -> int:
        """Run claimable jobs sequentially until none are ready (tests)."""
        n = 0
        while n < max_jobs:
            job = await self.claim()
            if job is None:
                return n
            await self.run_one(job)
            n += 1
        return n

    async def run_forever(self, stop: asyncio.Event) -> None:
        sem = asyncio.Semaphore(self.concurrency)
        running: set[asyncio.Task[None]] = set()
        while not stop.is_set():
            await sem.acquire()
            try:
                job = await self.claim()
            except Exception:
                log.exception("job.claim_failed")
                sem.release()
                await asyncio.sleep(2)
                continue
            if job is None:
                sem.release()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), self.idle_sleep_s)
                continue

            async def _go(j: ClaimedJob = job) -> None:
                try:
                    await self.run_one(j)
                finally:
                    sem.release()

            t = asyncio.create_task(_go())
            running.add(t)
            t.add_done_callback(running.discard)
        if running:
            await asyncio.wait(running, timeout=10)
