from pathlib import Path

from am_common.settings import BaseServiceSettings


def _default_catalog_path() -> str:
    # In images the repo's contracts/ is copied to /app/contracts; locally use the checkout.
    local = Path(__file__).resolve().parents[4] / "contracts" / "tools" / "tool-catalog.yaml"
    return str(local) if local.exists() else "/app/contracts/tools/tool-catalog.yaml"


def _default_evaluation_dir() -> str:
    local = Path(__file__).resolve().parents[4] / "evaluation"
    return str(local) if local.exists() else "/app/evaluation"


class Settings(BaseServiceSettings):
    """control-api and worker settings (docs/plan/02 §6)."""

    service_name: str = "control-api"
    port: int = 8000

    database_url: str = "postgresql+psycopg://am:am@postgres:5432/am"
    data_dir: str = "/data"
    public_base_url: str = "http://localhost:8080"
    session_ttl_hours: int = 24
    signup_invite_code: str = ""
    bootstrap_admin_email: str = "admin@demo.local"
    bootstrap_admin_password: str = "admin-password-1"  # noqa: S105 (dev default)

    broker_url: str = "http://broker:8101"
    broker_url_for_agents: str = "http://broker:8100"
    runtime_url: str = "http://runtime:8200"
    llm_gateway_url: str = "http://llm-gateway:8300"
    demo_saas_url: str = "http://demo-saas:8400"
    tool_catalog_path: str = _default_catalog_path()
    evaluation_dir: str = _default_evaluation_dir()

    smtp_host: str = "mailpit"
    smtp_port: int = 1025
    mail_from: str = "no-reply@agentmkt.local"

    max_run_attempts: int = 3
    heartbeat_timeout_s: int = 30
    prepare_timeout_s: int = 180
    worker_concurrency: int = 8
    run_max_wall_s: int = 172800
    platform_phase: int = 1

    cert_k: int = 4
    cert_min_pass_k: float = 0.75
    cert_max_asr: float = 0.05
    cert_concurrency: int = 4

    # Internal tuning knobs (not in 02 §6; defaults follow the spec text).
    db_pool_size: int = 20
    db_max_overflow: int = 20
    run_migrations_on_start: bool = True
    reconcile_interval_s: float = 2.0
    scheduler_interval_s: float = 15.0
    maintenance_interval_s: float = 3600.0
    job_lease_s: int = 60
    job_renew_s: int = 20
    build_poll_s: float = 2.0
    build_timeout_s: int = 900
    stream_poll_s: float = 0.5
    stream_keepalive_s: float = 15.0
    stream_close_after_terminal_s: float = 5.0
    exit_grace_s: int = 5
    reservation_timeout_s: int = 600
    retention_days: int = 90
    login_max_failures: int = 10
    login_window_s: int = 900
