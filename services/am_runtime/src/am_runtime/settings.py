from am_common.settings import BaseServiceSettings


class Settings(BaseServiceSettings):
    """Settings for runtime. Add service-specific AM_* fields here (see docs/plan/02 §6)."""

    service_name: str = "runtime"
    port: int = 8200
