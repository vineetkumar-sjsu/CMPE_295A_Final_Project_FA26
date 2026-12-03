from pathlib import Path
from typing import Literal

from am_common.settings import BaseServiceSettings

SERVICE_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseServiceSettings):
    """llm-gateway settings (docs/plan/02 §6)."""

    service_name: str = "llm-gateway"
    port: int = 8300

    data_dir: Path = Path("/data")
    llm_provider_mode: Literal["mock", "real"] = "mock"
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    ollama_url: str = ""
    llm_mock_rules_path: Path = SERVICE_ROOT / "config" / "mock_rules.yaml"
    llm_monthly_budget_micros: int = 50_000_000
    embed_backend: Literal["mock", "fastembed"] = "mock"
    #: Not in docs/plan/02 §6: fastembed model cache. Default `<data_dir>/llm-gateway/models`; the
    #: image sets it to a directory pre-filled at build time (06 §2.7).
    fastembed_cache_dir: Path | None = None
    #: Not in docs/plan/02 §6: location of the profile/price table (06 §2.2).
    llm_models_path: Path = SERVICE_ROOT / "config" / "models.yaml"

    @property
    def gateway_dir(self) -> Path:
        return self.data_dir / "llm-gateway"
