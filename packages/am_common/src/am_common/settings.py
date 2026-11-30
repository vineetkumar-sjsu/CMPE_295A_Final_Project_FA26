from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class BaseServiceSettings(BaseSettings):
    """Base for every service's settings. All variables use the AM_ prefix (docs/plan/02 §6)."""

    model_config = SettingsConfigDict(env_prefix="AM_", extra="ignore")

    env: Literal["dev", "test", "staging"] = "dev"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    internal_token: str = "dev-internal-token-change-me-0123456789"  # noqa: S105 (dev default)
    service_name: str = "service"
    port: int = 8000
