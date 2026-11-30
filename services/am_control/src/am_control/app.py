from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from am_common.app import create_base_app
from am_common.auth import internal_token_dependency
from am_common.health import health_router
from fastapi import Depends, FastAPI
from sqlalchemy import text

from am_control import __version__
from am_control.db.session import make_engine, make_sessionmaker
from am_control.deps import AppContext
from am_control.routes import auth, developer, installations, internal, phase2, runs
from am_control.routes import catalog as catalog_routes
from am_control.services.catalog_tools import Catalog, load_catalog
from am_control.services.clients import Clients
from am_control.settings import Settings


def create_app(
    settings: Settings | None = None,
    *,
    clients: Clients | None = None,
    catalog: Catalog | None = None,
) -> FastAPI:
    settings = settings or Settings()
    engine = make_engine(settings.database_url, settings.db_pool_size, settings.db_max_overflow)
    context = AppContext(
        settings=settings,
        sessionmaker=make_sessionmaker(engine),
        clients=clients or Clients.from_settings(settings),
        catalog=catalog if catalog is not None else load_catalog(settings.tool_catalog_path),
    )

    async def db_ready() -> bool:
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return True
        except Exception:  # noqa: BLE001
            return False

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await context.clients.aclose()
        await engine.dispose()

    app = create_base_app(service_name=settings.service_name, version=__version__,
                          readiness_checks=[db_ready])
    app.router.lifespan_context = lifespan
    app.state.ctx = context
    # The proxy routes /api/* here, so health is also served under the public prefix.
    app.include_router(health_router([db_ready]), prefix="/api/v1")
    for module in (auth, catalog_routes, developer, installations, runs, phase2):
        app.include_router(module.router)
    app.include_router(phase2.hooks_router)
    app.include_router(
        internal.router, dependencies=[Depends(internal_token_dependency(settings.internal_token))]
    )
    return app
