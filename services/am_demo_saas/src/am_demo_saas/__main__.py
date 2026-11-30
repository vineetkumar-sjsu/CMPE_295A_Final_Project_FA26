import uvicorn
from am_common.logging import configure_logging

from am_demo_saas.app import create_app
from am_demo_saas.settings import Settings


def main() -> None:
    settings = Settings()
    configure_logging(settings.service_name, settings.log_level)
    uvicorn.run(create_app(settings), host="0.0.0.0", port=settings.port, log_config=None)


if __name__ == "__main__":
    main()
