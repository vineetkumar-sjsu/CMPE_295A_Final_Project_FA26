from am_common.app import create_base_app
from fastapi import FastAPI

from am_broker import __version__
from am_broker.settings import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Agent-facing app on port 8100: /sdk/v1/* and (P3) /mcp."""
    settings = settings or Settings()
    return create_base_app(service_name=settings.service_name, version=__version__)


def create_internal_app(settings: Settings | None = None) -> FastAPI:
    """Platform-only app on port 8101: /internal/v1/* (run tokens, secrets)."""
    settings = settings or Settings()
    return create_base_app(service_name=f"{settings.service_name}-internal", version=__version__)
