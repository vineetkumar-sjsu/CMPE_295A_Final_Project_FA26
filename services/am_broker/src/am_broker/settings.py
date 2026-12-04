from am_common.settings import BaseServiceSettings


class Settings(BaseServiceSettings):
    """Broker settings (docs/plan/02 §6)."""

    service_name: str = "broker"
    port: int = 8100  # agent-facing: /sdk/v1, /mcp (reachable from agent workloads)
    internal_port: int = (
        8101  # platform-only: /internal/v1 (never reachable from agents on staging)
    )

    control_url: str = "http://control-api:8000"
    llm_gateway_url: str = "http://llm-gateway:8300"
    demo_saas_url: str = "http://demo-saas:8400"
    tool_catalog_path: str | None = None  # AM_TOOL_CATALOG_PATH; None = find it in the checkout

    run_token_key: str = "dev-run-token-key-change-me-0123456789abcdef"  # noqa: S105 (dev default)
    status_cache_s: float = 2.0
    rate_limit_per_s: float = 50.0  # per run token on /sdk/v1 (11 P2-SP-05); 0 disables

    # P2: vault (05 §5.1). "version:base64(32 bytes)" comma list.
    broker_master_keys: str = ""
    broker_active_key_version: int = 1
    stripe_api_base: str = "https://api.stripe.com"
