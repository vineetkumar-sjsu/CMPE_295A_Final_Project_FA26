import asyncio

import structlog
import uvicorn
from am_common.logging import configure_logging

from am_control.app import create_app
from am_control.migrate import upgrade_head
from am_control.seed import seed
from am_control.settings import Settings

log = structlog.get_logger()


def main() -> None:
    settings = Settings()
    configure_logging(settings.service_name, settings.log_level)
    app = create_app(settings)
    if settings.run_migrations_on_start:
        upgrade_head(settings.database_url)  # advisory-locked (docs/plan/04 §5)
        log.info("migrations.applied")

    async def _seed() -> None:
        await seed(app.state.ctx.sessionmaker, settings)
        await app.state.ctx.sessionmaker.kw["bind"].dispose()

    asyncio.run(_seed())
    uvicorn.run(app, host="0.0.0.0", port=settings.port, log_config=None,
                timeout_graceful_shutdown=10)


if __name__ == "__main__":
    main()
