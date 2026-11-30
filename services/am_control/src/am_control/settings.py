from am_common.settings import BaseServiceSettings


class Settings(BaseServiceSettings):
    """Settings for control. Add service-specific AM_* fields here (see docs/plan/02 §6)."""

    service_name: str = "control-api"
    port: int = 8000
