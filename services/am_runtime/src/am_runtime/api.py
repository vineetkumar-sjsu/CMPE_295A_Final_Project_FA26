"""Runtime `/internal/v1` routes (docs/plan/06 §1.1-1.2). Caller: the worker (VK)."""

from typing import Annotated

from am_common.auth import internal_token_dependency
from am_contracts.runtime import (
    BuildAccepted,
    BuildCreate,
    BuildStatus,
    Capacity,
    ContainerCreate,
    ContainerCreated,
    ContainerLogs,
    ContainerStatus,
    ContainerStop,
)
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse

from am_runtime.builds import BuildService
from am_runtime.containers import ContainerService


def _builds(request: Request) -> BuildService:
    service: BuildService = request.app.state.builds
    return service


def _containers(request: Request) -> ContainerService:
    service: ContainerService = request.app.state.containers
    return service


Builds = Annotated[BuildService, Depends(_builds)]
Containers = Annotated[ContainerService, Depends(_containers)]


def build_router(internal_token: str) -> APIRouter:
    router = APIRouter(
        prefix="/internal/v1", dependencies=[Depends(internal_token_dependency(internal_token))]
    )

    @router.post("/builds", status_code=202, response_model=BuildAccepted, tags=["builds"])
    async def create_build(body: BuildCreate, builds: Builds) -> BuildAccepted:
        """Queue an image build for an agent version (idempotent by `version_id`)."""
        return await builds.submit(body)

    @router.get("/builds/{build_id}", response_model=BuildStatus, tags=["builds"])
    async def get_build(build_id: str, builds: Builds) -> BuildStatus:
        return builds.get(build_id)

    @router.get("/builds/{build_id}/log", response_class=PlainTextResponse, tags=["builds"])
    async def get_build_log(build_id: str, builds: Builds) -> PlainTextResponse:
        """Full build log as text/plain (≤ 1 MB)."""
        return PlainTextResponse(builds.full_log(build_id))

    @router.post(
        "/containers",
        status_code=201,
        response_model=ContainerCreated,
        responses={200: {"model": ContainerCreated, "description": "Container already existed"}},
        tags=["containers"],
    )
    async def create_container(body: ContainerCreate, containers: Containers) -> JSONResponse:
        """Create and start a hardened agent container (idempotent by run_id + attempt)."""
        result, created = await containers.create(body)
        return JSONResponse(status_code=201 if created else 200, content=result.model_dump())

    @router.get("/containers/{ref}", response_model=ContainerStatus, tags=["containers"])
    async def get_container(ref: str, containers: Containers) -> ContainerStatus:
        """Container state; unknown refs return `state=missing` with 200."""
        return await containers.status(ref)

    @router.get("/containers/{ref}/logs", response_model=ContainerLogs, tags=["containers"])
    async def get_container_logs(
        ref: str, containers: Containers, tail: Annotated[int, Query(ge=1, le=2000)] = 200
    ) -> ContainerLogs:
        return ContainerLogs(lines=await containers.logs(ref, tail))

    @router.post("/containers/{ref}/stop", status_code=202, tags=["containers"])
    async def stop_container(
        ref: str, body: ContainerStop, containers: Containers
    ) -> dict[str, object]:
        """SIGTERM, then SIGKILL after `grace_s` (asynchronous)."""
        containers.stop(ref, body.grace_s)
        return {}

    @router.delete(
        "/containers/{ref}", status_code=204, response_class=Response, tags=["containers"]
    )
    async def delete_container(ref: str, containers: Containers) -> Response:
        """Force-remove the container (and its per-run network in P2); missing → 204."""
        await containers.delete(ref)
        return Response(status_code=204)

    @router.get("/capacity", response_model=Capacity, tags=["capacity"])
    async def get_capacity(containers: Containers) -> Capacity:
        return await containers.capacity()

    return router
