from collections.abc import Sequence

from fastapi import FastAPI

from am_common.errors import install_error_handlers
from am_common.health import ReadinessCheck, health_router
from am_common.request_id import RequestIdMiddleware


def create_base_app(
    service_name: str, version: str, readiness_checks: Sequence[ReadinessCheck] = ()
) -> FastAPI:
    """Every service starts from this: error envelope, request ids, /healthz and /readyz."""
    app = FastAPI(title=service_name, version=version)
    app.add_middleware(RequestIdMiddleware)
    install_error_handlers(app)
    app.include_router(health_router(readiness_checks))
    return app
