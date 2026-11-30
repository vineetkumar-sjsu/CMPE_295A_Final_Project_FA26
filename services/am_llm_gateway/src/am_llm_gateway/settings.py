from am_common.settings import BaseServiceSettings


class Settings(BaseServiceSettings):
    """Settings for llm-gateway. Add service-specific AM_* fields here (see docs/plan/02 §6)."""

    service_name: str = "llm-gateway"
    port: int = 8300
