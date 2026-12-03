"""LLM gateway `/internal/v1` routes (docs/plan/06 §2.1).

Callers: broker (chat), control-api and worker (embed, per-run mock rules).
"""

import asyncio
from pathlib import Path
from uuid import UUID

from am_common.auth import internal_token_dependency
from am_common.errors import ApiError
from am_contracts.llm import (
    BudgetResponse,
    ChatRequest,
    ChatResponse,
    EmbedRequest,
    EmbedResponse,
    MockRulesPut,
    ProfilesResponse,
)
from fastapi import APIRouter, Depends, Response

from am_llm_gateway import embeddings
from am_llm_gateway.service import ChatService
from am_llm_gateway.stores import RunRulesStore


def build_router(
    internal_token: str,
    service: ChatService,
    run_rules: RunRulesStore,
    embed_backend: str,
    *,
    embed_cache_dir: Path | None = None,
) -> APIRouter:
    router = APIRouter(
        prefix="/internal/v1", dependencies=[Depends(internal_token_dependency(internal_token))]
    )

    @router.post("/chat", response_model=ChatResponse, tags=["chat"])
    async def chat(body: ChatRequest) -> ChatResponse:
        """Chat completion with optional JSON-schema structured output (one repair attempt)."""
        return await service.chat(body)

    @router.post("/embed", response_model=EmbedResponse, tags=["embeddings"])
    async def embed(body: EmbedRequest) -> EmbedResponse:
        """384-dimensional L2-normalised embeddings."""
        try:
            vectors, model = await asyncio.to_thread(
                embeddings.embed, body.texts, embed_backend, cache_dir=embed_cache_dir
            )
        except embeddings.EmbeddingsUnavailable as exc:
            raise ApiError(503, "MODEL_UNAVAILABLE", str(exc)) from exc
        return EmbedResponse(vectors=vectors, model=model)

    @router.get("/profiles", response_model=ProfilesResponse, tags=["profiles"])
    async def profiles() -> ProfilesResponse:
        return service.profiles()

    @router.get("/budget", response_model=BudgetResponse, tags=["budget"])
    async def budget() -> BudgetResponse:
        return service.budget_status()

    @router.put(
        "/mock-rules/runs/{run_id}", status_code=204, response_class=Response, tags=["mock"]
    )
    async def put_run_mock_rules(run_id: UUID, body: MockRulesPut) -> Response:
        """Per-run mock rules (certification/evaluation trials; mock mode only)."""
        await asyncio.to_thread(run_rules.put, run_id, body.rules)
        return Response(status_code=204)

    return router
