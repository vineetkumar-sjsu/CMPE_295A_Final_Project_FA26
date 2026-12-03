from am_common.app import create_base_app
from fastapi import FastAPI

from am_llm_gateway import __version__
from am_llm_gateway.api import build_router
from am_llm_gateway.settings import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    app = create_base_app(service_name=settings.service_name, version=__version__)
    app.include_router(build_router(settings.internal_token))
    return app
