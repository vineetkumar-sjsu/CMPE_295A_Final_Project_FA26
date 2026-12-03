from collections.abc import Mapping

import structlog
from am_common.app import create_base_app
from fastapi import FastAPI

from am_llm_gateway import __version__
from am_llm_gateway.api import build_router
from am_llm_gateway.models_config import load_models
from am_llm_gateway.providers import (
    AnthropicProvider,
    OllamaProvider,
    OpenAIProvider,
    Provider,
    ProviderUnavailable,
)
from am_llm_gateway.service import ChatService, GlobalRules
from am_llm_gateway.settings import Settings
from am_llm_gateway.stores import BudgetStore, RunRulesStore


def default_providers(settings: Settings) -> dict[str, Provider]:
    """Real providers that are configured (06 §2.4). Missing ones answer 503 MODEL_UNAVAILABLE."""
    providers: dict[str, Provider] = {}
    if settings.anthropic_api_key:
        providers["anthropic"] = AnthropicProvider(settings.anthropic_api_key)
    if settings.openai_api_key:
        try:
            providers["openai"] = OpenAIProvider(settings.openai_api_key)
        except ProviderUnavailable as exc:  # the optional `openai` extra is not installed
            structlog.get_logger().warning(
                "provider.unavailable", provider="openai", error=str(exc)
            )
    if settings.ollama_url:
        providers["ollama"] = OllamaProvider(settings.ollama_url)
    return providers


def create_app(
    settings: Settings | None = None, *, providers: Mapping[str, Provider] | None = None
) -> FastAPI:
    settings = settings or Settings()
    app = create_base_app(service_name=settings.service_name, version=__version__)
    gateway_dir = settings.gateway_dir
    run_rules = RunRulesStore(gateway_dir / "mock-rules")
    service = ChatService(
        mode=settings.llm_provider_mode,
        models=load_models(settings.llm_models_path),
        providers=providers if providers is not None else default_providers(settings),
        budget=BudgetStore(gateway_dir, settings.llm_monthly_budget_micros),
        run_rules=run_rules,
        global_rules=GlobalRules(settings.llm_mock_rules_path),
    )
    app.state.chat_service = service
    app.include_router(
        build_router(
            settings.internal_token,
            service,
            run_rules,
            settings.embed_backend,
            embed_cache_dir=settings.fastembed_cache_dir or gateway_dir / "models",
        )
    )
    return app
