"""Worker process: job runner, reconciler, scheduler, maintenance (docs/plan/04 §4)."""

import asyncio
import contextlib
import signal
from collections.abc import Awaitable, Callable

import httpx
import structlog
from am_common.logging import configure_logging

from am_control.db.session import make_engine, make_sessionmaker
from am_control.deps import AppContext
from am_control.services.catalog_tools import load_catalog
from am_control.services.clients import Clients
from am_control.settings import Settings
from am_control.work.handlers import build_handlers
from am_control.work.maintenance import run_maintenance
from am_control.work.reconciler import Reconciler
from am_control.work.runner import JobRunner
from am_control.work.scheduler import fire_due

log = structlog.get_logger()


def build_context(settings: Settings) -> AppContext:
    engine = make_engine(settings.database_url, settings.db_pool_size, settings.db_max_overflow)
    return AppContext(settings=settings, sessionmaker=make_sessionmaker(engine),
                      clients=Clients.from_settings(settings),
                      catalog=load_catalog(settings.tool_catalog_path))


async def _loop(name: str, interval: float, fn: Callable[[], Awaitable[object]],
                stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await fn()
        except Exception:  # noqa: BLE001 - keep the loop alive
            log.exception("worker.loop_failed", loop=name)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), interval)


async def _wait_for_control_api(settings: Settings, stop: asyncio.Event) -> None:
    """The worker never migrates; it waits until control-api (which does) is healthy."""
    url = f"http://127.0.0.1:{settings.port}/healthz"
    if settings.env != "test":
        url = "http://control-api:8000/healthz"
    async with httpx.AsyncClient(timeout=3) as client:
        while not stop.is_set():
            try:
                if (await client.get(url)).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(1)


async def run(settings: Settings, stop: asyncio.Event | None = None) -> None:
    stop = stop or asyncio.Event()
    await _wait_for_control_api(settings, stop)
    c = build_context(settings)
    runner = JobRunner(c.sessionmaker, build_handlers(c), concurrency=settings.worker_concurrency,
                       lease_s=settings.job_lease_s, renew_s=settings.job_renew_s)
    reconciler = Reconciler(c)
    tasks = [
        asyncio.create_task(runner.run_forever(stop)),
        asyncio.create_task(_loop("reconciler", settings.reconcile_interval_s, reconciler.tick,
                                  stop)),
        asyncio.create_task(_loop("maintenance", settings.maintenance_interval_s,
                                  lambda: run_maintenance(c), stop)),
    ]
    if settings.platform_phase >= 2:
        tasks.append(asyncio.create_task(
            _loop("scheduler", settings.scheduler_interval_s, lambda: fire_due(c), stop)))
    log.info("worker.started", worker_id=runner.worker_id)
    await stop.wait()
    await asyncio.wait(tasks, timeout=15)
    await c.clients.aclose()


def main() -> None:
    settings = Settings()
    configure_logging("worker", settings.log_level)
    stop = asyncio.Event()

    async def _main() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        await run(settings, stop)

    asyncio.run(_main())


if __name__ == "__main__":
    main()
