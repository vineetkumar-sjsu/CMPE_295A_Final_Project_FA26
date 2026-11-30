from am_common.settings import BaseServiceSettings


class Settings(BaseServiceSettings):
    """Broker settings (docs/plan/02 §6)."""

    service_name: str = "broker"
    port: int = 8100  # agent-facing: /sdk/v1, /mcp (reachable from agent workloads)
    internal_port: int = (
        8101  # platform-only: /internal/v1 (never reachable from agents on staging)
    )
