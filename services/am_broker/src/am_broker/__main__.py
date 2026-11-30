import asyncio

import uvicorn
from am_common.logging import configure_logging

from am_broker.app import create_app, create_internal_app
from am_broker.settings import Settings


async def serve(settings: Settings) -> None:
    servers = [
        uvicorn.Server(
            uvicorn.Config(
                create_app(settings), host="0.0.0.0", port=settings.port, log_config=None
            )
        ),
        uvicorn.Server(
            uvicorn.Config(
                create_internal_app(settings),
                host="0.0.0.0",
                port=settings.internal_port,
                log_config=None,
            )
        ),
    ]
    await asyncio.gather(*(s.serve() for s in servers))


def main() -> None:
    settings = Settings()
    configure_logging(settings.service_name, settings.log_level)
    asyncio.run(serve(settings))


if __name__ == "__main__":
    main()
