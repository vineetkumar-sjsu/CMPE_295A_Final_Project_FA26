import asyncio
import contextlib
from collections.abc import AsyncIterator

import structlog
from am_common.app import create_base_app
from fastapi import FastAPI

from am_runtime import __version__
from am_runtime.api import build_router
from am_runtime.builds import BuildService
from am_runtime.containers import ContainerService
from am_runtime.docker_ops import DockerOps, EngineDockerOps
from am_runtime.settings import Settings

log = structlog.get_logger()


async def _gc_loop(containers: ContainerService, interval_s: int) -> None:
    while True:
        await asyncio.sleep(interval_s)
        try:
            counts = await containers.collect_garbage()
            if any(counts.values()):
                log.info("gc.done", **counts)
        except Exception:
            log.exception("gc.failed")


def create_app(settings: Settings | None = None, ops: DockerOps | None = None) -> FastAPI:
    settings = settings or Settings()
    ops = ops or EngineDockerOps(settings.docker_host)
    builds = BuildService(settings, ops)
    containers = ContainerService(settings, ops)

    async def docker_ready() -> bool:
        return await asyncio.to_thread(ops.ping)

    app = create_base_app(
        service_name=settings.service_name, version=__version__, readiness_checks=[docker_ready]
    )
    app.state.settings = settings
    app.state.builds = builds
    app.state.containers = containers

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        builds.start()
        tasks = [
            asyncio.create_task(builds.worker(), name="build-worker"),
            asyncio.create_task(_gc_loop(containers, settings.gc_interval_s), name="gc"),
        ]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    app.router.lifespan_context = lifespan
    app.include_router(build_router(settings.internal_token))
    return app
