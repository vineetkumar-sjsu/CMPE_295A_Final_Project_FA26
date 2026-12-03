"""LLM gateway `/internal/v1` routes (docs/plan/06 §2.1).

Callers: broker (chat), control-api and worker (embed, per-run mock rules).
P1-NG-00 declares every route with its contract models; each returns `501 NOT_IMPLEMENTED`
until P1-NG-07 implements it.
"""

from typing import NoReturn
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


def _not_implemented() -> NoReturn:
    raise ApiError(501, "NOT_IMPLEMENTED", "Not implemented yet")


def build_router(internal_token: str) -> APIRouter:
    router = APIRouter(
        prefix="/internal/v1", dependencies=[Depends(internal_token_dependency(internal_token))]
    )

    @router.post("/chat", response_model=ChatResponse, tags=["chat"])
    async def chat(body: ChatRequest) -> ChatResponse:
        """Chat completion with optional JSON-schema structured output (one repair attempt)."""
        _not_implemented()

    @router.post("/embed", response_model=EmbedResponse, tags=["embeddings"])
    async def embed(body: EmbedRequest) -> EmbedResponse:
        """384-dimensional L2-normalised embeddings."""
        _not_implemented()

    @router.get("/profiles", response_model=ProfilesResponse, tags=["profiles"])
    async def profiles() -> ProfilesResponse:
        _not_implemented()

    @router.get("/budget", response_model=BudgetResponse, tags=["budget"])
    async def budget() -> BudgetResponse:
        _not_implemented()

    @router.put(
        "/mock-rules/runs/{run_id}", status_code=204, response_class=Response, tags=["mock"]
    )
    async def put_run_mock_rules(run_id: UUID, body: MockRulesPut) -> Response:
        """Per-run mock rules (certification/evaluation trials; mock mode only)."""
        _not_implemented()

    return router
