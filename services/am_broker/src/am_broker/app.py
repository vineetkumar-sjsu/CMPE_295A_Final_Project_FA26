"""Broker apps: agent-facing (port 8100) and platform-internal (port 8101).

docs/plan/05. Every route is declared here with its exact shape so that `make contracts`
produces the real OpenAPI document; the body of each is `not_implemented()` until the
corresponding task (P1-SP-04) lands.
"""

from typing import NoReturn

from am_common.app import create_base_app
from am_common.errors import ApiError
from am_contracts.broker_internal import (
    RunTokenRequest,
    RunTokenResponse,
    SecretsRequest,
    SecretsResponse,
    ToolsResponse,
)
from am_contracts.sdk_api import (
    ActionsClaimRequest,
    ActionsClaimResponse,
    ActionsCompleteRequest,
    ActionsCompleteResponse,
    AgentsRunStatusResponse,
    AgentsStartRequest,
    AgentsStartResponse,
    ChatRequest,
    ChatResponse,
    EventsRequest,
    EventsResponse,
    HandshakeRequest,
    HandshakeResponse,
    HeartbeatResponse,
    HumanRequestCreate,
    HumanRequestResponse,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
    ResultRequest,
    ResultResponse,
    ToolCallRequest,
    ToolCallResponse,
    ToolsListResponse,
)
from fastapi import APIRouter, FastAPI, Header

from am_broker import __version__
from am_broker.settings import Settings


def not_implemented() -> NoReturn:
    raise ApiError(501, "NOT_IMPLEMENTED", "Not implemented yet (see docs/plan/05)")


def _sdk_router() -> APIRouter:
    router = APIRouter(prefix="/sdk/v1", tags=["sdk"])

    @router.post("/handshake", response_model=HandshakeResponse)
    async def handshake(body: HandshakeRequest) -> HandshakeResponse:
        not_implemented()

    @router.post("/heartbeat", response_model=HeartbeatResponse)
    async def heartbeat() -> HeartbeatResponse:
        not_implemented()

    @router.post("/events", response_model=EventsResponse)
    async def events(body: EventsRequest) -> EventsResponse:
        not_implemented()

    @router.post("/result", response_model=ResultResponse)
    async def result(body: ResultRequest) -> ResultResponse:
        not_implemented()

    @router.post("/llm/chat", response_model=ChatResponse)
    async def llm_chat(body: ChatRequest) -> ChatResponse:
        not_implemented()

    @router.get("/tools", response_model=ToolsListResponse)
    async def list_tools() -> ToolsListResponse:
        not_implemented()

    @router.post("/tools/{tool}", response_model=ToolCallResponse)
    async def call_tool(tool: str, body: ToolCallRequest) -> ToolCallResponse:
        not_implemented()

    @router.post("/human/requests", response_model=HumanRequestResponse)
    async def create_human_request(body: HumanRequestCreate) -> HumanRequestResponse:
        not_implemented()

    @router.get("/human/requests/{request_id}", response_model=HumanRequestResponse)
    async def get_human_request(request_id: str, wait: int = 0) -> HumanRequestResponse:
        not_implemented()

    @router.post("/actions/claim", response_model=ActionsClaimResponse)
    async def actions_claim(
        body: ActionsClaimRequest, x_claim_token: str | None = Header(default=None)
    ) -> ActionsClaimResponse:
        not_implemented()

    @router.post("/actions/complete", response_model=ActionsCompleteResponse)
    async def actions_complete(
        body: ActionsCompleteRequest, x_claim_token: str | None = Header(default=None)
    ) -> ActionsCompleteResponse:
        not_implemented()

    @router.post("/knowledge/search", response_model=KnowledgeSearchResponse)
    async def knowledge_search(body: KnowledgeSearchRequest) -> KnowledgeSearchResponse:
        """P2."""
        not_implemented()

    @router.post("/agents/start", response_model=AgentsStartResponse)
    async def agents_start(body: AgentsStartRequest) -> AgentsStartResponse:
        """P3."""
        not_implemented()

    @router.get("/agents/runs/{run_id}", response_model=AgentsRunStatusResponse)
    async def agents_run_status(run_id: str, wait: int = 0) -> AgentsRunStatusResponse:
        """P3."""
        not_implemented()

    return router


def _internal_router() -> APIRouter:
    router = APIRouter(prefix="/internal/v1", tags=["internal"])

    @router.post("/run-tokens", response_model=RunTokenResponse)
    async def mint_run_token(body: RunTokenRequest) -> RunTokenResponse:
        not_implemented()

    @router.post("/secrets", response_model=SecretsResponse)
    async def encrypt_secret(body: SecretsRequest) -> SecretsResponse:
        """P2."""
        not_implemented()

    @router.get("/tools", response_model=ToolsResponse)
    async def tools_view() -> ToolsResponse:
        not_implemented()

    return router


def create_app(settings: Settings | None = None) -> FastAPI:
    """Agent-facing app on port 8100: `/sdk/v1/*` and (P3) `/mcp`."""
    settings = settings or Settings()
    app = create_base_app(service_name=settings.service_name, version=__version__)
    app.include_router(_sdk_router())
    return app


def create_internal_app(settings: Settings | None = None) -> FastAPI:
    """Platform-only app on port 8101: `/internal/v1/*` (run tokens, secrets)."""
    settings = settings or Settings()
    app = create_base_app(service_name=f"{settings.service_name}-internal", version=__version__)
    app.include_router(_internal_router())
    return app
