from am_common.app import create_base_app
from am_common.health import health_router
from fastapi import FastAPI

from am_control import __version__
from am_control.settings import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    app = create_base_app(service_name=settings.service_name, version=__version__)
    # The proxy routes /api/* here, so health is also served under the public prefix.
    app.include_router(health_router(), prefix="/api/v1")
    return app
