"""Runtime `/internal/v1` routes (docs/plan/06 §1.1-1.2). Caller: the worker (VK).

P1-NG-00 declares every route with its contract models. Container routes return
`501 NOT_IMPLEMENTED` until P1-NG-06 implements them.

Builds are the exception: until P1-NG-06 they are accepted and immediately reported as
`failed` ("not implemented yet"), so the worker records a definite verdict for a published
version instead of retrying a 5xx until its build timeout.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, NoReturn

from am_common.auth import internal_token_dependency
from am_common.errors import ApiError
from am_contracts.runtime import (
    BuildAccepted,
    BuildCreate,
    BuildState,
    BuildStatus,
    Capacity,
    ContainerCreate,
    ContainerCreated,
    ContainerLogs,
    ContainerStatus,
    ContainerStop,
)
from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import PlainTextResponse


def _not_implemented() -> NoReturn:
    raise ApiError(501, "NOT_IMPLEMENTED", "Not implemented yet")


BUILDS_NOT_IMPLEMENTED = "runtime builds are not implemented yet (P1-NG-06)"
_BUILD_NAMESPACE = uuid.UUID("5f0c3b52-7d0e-4c1e-9a55-1f3c2b7c9e10")


def build_router(internal_token: str) -> APIRouter:
    builds: dict[str, BuildStatus] = {}

    router = APIRouter(
        prefix="/internal/v1", dependencies=[Depends(internal_token_dependency(internal_token))]
    )

    @router.post("/builds", status_code=202, response_model=BuildAccepted, tags=["builds"])
    async def create_build(body: BuildCreate) -> BuildAccepted:
        """Queue an image build for an agent version (idempotent by `version_id`)."""
        build_id = str(uuid.uuid5(_BUILD_NAMESPACE, str(body.version_id)))
        if build_id not in builds:
            now = datetime.now(UTC)
            builds[build_id] = BuildStatus(
                build_id=build_id,
                version_id=body.version_id,
                state=BuildState.failed,
                log_tail=BUILDS_NOT_IMPLEMENTED,
                error=BUILDS_NOT_IMPLEMENTED,
                started_at=now,
                finished_at=now,
            )
        return BuildAccepted(build_id=build_id, state=BuildState.queued)

    @router.get("/builds/{build_id}", response_model=BuildStatus, tags=["builds"])
    async def get_build(build_id: str) -> BuildStatus:
        if build_id not in builds:
            raise ApiError(404, "NOT_FOUND", "Build not found")
        return builds[build_id]

    @router.get("/builds/{build_id}/log", response_class=PlainTextResponse, tags=["builds"])
    async def get_build_log(build_id: str) -> PlainTextResponse:
        """Full build log as text/plain (≤ 1 MB)."""
        if build_id not in builds:
            raise ApiError(404, "NOT_FOUND", "Build not found")
        return PlainTextResponse(builds[build_id].log_tail + "\n")

    @router.post(
        "/containers",
        status_code=201,
        response_model=ContainerCreated,
        responses={200: {"model": ContainerCreated, "description": "Container already existed"}},
        tags=["containers"],
    )
    async def create_container(body: ContainerCreate) -> ContainerCreated:
        """Create and start a hardened agent container (idempotent by run_id + attempt)."""
        _not_implemented()

    @router.get("/containers/{ref}", response_model=ContainerStatus, tags=["containers"])
    async def get_container(ref: str) -> ContainerStatus:
        """Container state; unknown refs return `state=missing` with 200."""
        _not_implemented()

    @router.get("/containers/{ref}/logs", response_model=ContainerLogs, tags=["containers"])
    async def get_container_logs(
        ref: str, tail: Annotated[int, Query(ge=1, le=2000)] = 200
    ) -> ContainerLogs:
        _not_implemented()

    @router.post("/containers/{ref}/stop", status_code=202, tags=["containers"])
    async def stop_container(ref: str, body: ContainerStop) -> dict[str, object]:
        """SIGTERM, then SIGKILL after `grace_s` (asynchronous)."""
        _not_implemented()

    @router.delete(
        "/containers/{ref}", status_code=204, response_class=Response, tags=["containers"]
    )
    async def delete_container(ref: str) -> Response:
        """Force-remove the container (and its per-run network in P2); missing → 204."""
        _not_implemented()

    @router.get("/capacity", response_model=Capacity, tags=["capacity"])
    async def get_capacity() -> Capacity:
        _not_implemented()

    return router
