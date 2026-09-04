from collections.abc import Awaitable, Callable, Sequence

from fastapi import APIRouter
from fastapi.responses import JSONResponse

ReadinessCheck = Callable[[], Awaitable[bool]]


def health_router(readiness_checks: Sequence[ReadinessCheck] = ()) -> APIRouter:
    """GET /healthz (liveness, no auth) and GET /readyz (dependencies reachable)."""
    router = APIRouter(tags=["health"])

    @router.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/readyz", response_model=None)
    async def readyz() -> JSONResponse | dict[str, str]:
        for check in readiness_checks:
            if not await check():
                return JSONResponse(status_code=503, content={"status": "unavailable"})
        return {"status": "ok"}

    return router
