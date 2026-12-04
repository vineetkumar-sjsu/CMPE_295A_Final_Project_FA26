from am_common.settings import BaseServiceSettings


class Settings(BaseServiceSettings):
    """Settings for demo-saas (docs/plan/02 §6)."""

    service_name: str = "demo-saas"
    port: int = 8400
    data_dir: str = "/data"  # AM_DATA_DIR; workspaces live in <data_dir>/demo-saas/
    webhook_timeout_s: float = 5.0
