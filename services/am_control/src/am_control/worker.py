"""Worker process: job runner, reconciler, scheduler (docs/plan/04 §4). Skeleton only."""

import asyncio

import structlog
from am_common.logging import configure_logging

from am_control.settings import Settings

log = structlog.get_logger()


async def run() -> None:
    while True:
        log.debug("worker.idle")
        await asyncio.sleep(5)


def main() -> None:
    settings = Settings()
    configure_logging("worker", settings.log_level)
    log.info("worker.started")
    asyncio.run(run())


if __name__ == "__main__":
    main()
