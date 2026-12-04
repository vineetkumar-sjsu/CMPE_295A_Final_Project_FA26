"""Broker apps: agent-facing (port 8100) and platform-internal (port 8101). docs/plan/05."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any, NoReturn

import httpx
from am_common.app import create_base_app
from am_common.auth import internal_token_dependency
from am_common.errors import ApiError
from am_contracts.broker_internal import (
    RunTokenRequest,
    RunTokenResponse,
    SecretsRequest,
    SecretsResponse,
    ToolsResponse,
)
from am_contracts.events import AGENT_EVENT_TYPES
from am_contracts.llm import PROFILE_NAMES
from am_contracts.sdk_api import (
    ActionsClaimRequest,
    ActionsClaimResponse,
    ActionsCompleteResponse,
    AgentsRunStatusResponse,
    AgentsStartRequest,
    AgentsStartResponse,
    ChatRequest,
    ChatResponse,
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
from am_contracts.tools import ToolCatalog, load_tool_catalog
from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from am_broker import __version__
from am_broker.auth import Principal, authenticate
from am_broker.control import ControlClient
from am_broker.crypto import Vault
from am_broker.executor import Executor, LiveBackend
from am_broker.ratelimit import rate_limit_middleware
from am_broker.settings import Settings
from am_broker.stripe_live import LiveStripe
from am_broker.tokens import mint_for_run, refresh_if_needed, verify
from am_broker.upstream import Upstream

MAX_CHAT_CHARS = 400_000


def not_implemented() -> NoReturn:
    raise ApiError(501, "NOT_IMPLEMENTED", "Not implemented yet (P3, see docs/plan/05)")


# WORKAROUND(CR-1): `am_contracts.sdk_api.AgentEventIn.type` is a closed Literal, so a batch
# holding one platform event type would fail validation as a whole, while 05 §3.1 requires
# rejecting just that event with EVENT_TYPE_NOT_ALLOWED. Until CR-1 is decided the broker
# accepts any type string here and rejects per event.
class _AgentEventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_event_id: Annotated[str, Field(min_length=1, max_length=64)]
    type: Annotated[str, Field(min_length=1, max_length=64)]
    occurred_at: datetime
    payload: dict[str, Any]


class _EventsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: Annotated[list[_AgentEventIn], Field(min_length=1, max_length=200)]


# WORKAROUND(CR-2): `ActionsCompleteRequest.result` / `ActionsClaimResponse.result` are typed as
# objects, but an action's result is any JSON value (control-api's ActionCompleteRequest and the
# SDK's `actions.once` accept Any). Accept and return any JSON value until CR-2 is decided.
class _ActionsCompleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: Annotated[str, Field(min_length=1, max_length=128)]
    result: Any = None
    force: bool = False


def load_catalog(settings: Settings) -> ToolCatalog:
    if settings.tool_catalog_path:
        return load_tool_catalog(settings.tool_catalog_path)
    from demo_saas_core._catalog import get_catalog  # finds contracts/ in a checkout

    return get_catalog()


class Broker:
    """Everything one agent-facing app instance holds: clients, caches, executor."""

    def __init__(
        self,
        settings: Settings,
        *,
        catalog: ToolCatalog | None = None,
        live: LiveBackend | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        token = settings.internal_token
        self.control_up = Upstream(
            "control-api", settings.control_url, token, max_connections=200, transport=transport
        )
        self.llm = Upstream(
            "llm-gateway",
            settings.llm_gateway_url,
            token,
            max_connections=100,
            timeout_s=180.0,
            transport=transport,
        )
        self.demo_saas = Upstream(
            "demo-saas", settings.demo_saas_url, token, max_connections=100, transport=transport
        )
        self.control = ControlClient(self.control_up, settings.status_cache_s)
        self.catalog = catalog or load_catalog(settings)
        # max_input_wait_s per run, learned at the handshake (used as the approval timeout).
        self._input_wait: dict[str, tuple[float, int]] = {}
        self.executor = Executor(
            self.catalog,
            self.control,
            self.demo_saas,
            live=live,
            input_wait_s=self.input_wait_s,
        )

    def input_wait_s(self, run_id: str) -> int:
        hit = self._input_wait.get(run_id)
        return hit[1] if hit else 86400

    def remember_limits(self, run_id: str, max_input_wait_s: int) -> None:
        now = time.monotonic()
        if len(self._input_wait) > 10_000:
            self._input_wait = {k: v for k, v in self._input_wait.items() if v[0] > now}
        self._input_wait[run_id] = (now + 172800, max_input_wait_s)

    async def principal(self, request: Request, gate: Any = "default") -> Principal:
        return await authenticate(
            request, key=self.settings.run_token_key, control=self.control, gate=gate
        )

    async def aclose(self) -> None:
        for up in (self.control_up, self.llm, self.demo_saas):
            await up.aclose()


def _sdk_router(b: Broker) -> APIRouter:
    router = APIRouter(prefix="/sdk/v1", tags=["sdk"])

    # --- lifecycle (05 §3.1) ----------------------------------------------------------

    @router.post("/handshake", response_model=HandshakeResponse)
    async def handshake(body: HandshakeRequest, request: Request) -> dict[str, Any]:
        p = await b.principal(request, "handshake")
        if body.agent_slug != p.claims.agent_slug:
            raise ApiError(403, "FORBIDDEN", "agent_slug does not match the run token")
        started = await b.control.attempt(
            p.run_id,
            p.attempt,
            "start",
            {"protocol": body.protocol, "sdk_version": body.sdk_version},
        )
        b.control.forget_status(p.run_id)  # preparing -> running
        b.remember_limits(p.run_id, int(started["limits"]["max_input_wait_s"]))
        run = {k: v for k, v in started["run"].items() if k != "tenant_id"}
        return {
            "run": run,
            "config": started["config"],
            "mode": started["mode"],
            "capabilities": sorted(p.claims.caps),
            "limits": started["limits"],
            "heartbeat_interval_s": 10,
            "server_time": datetime.now(UTC),
        }

    @router.post("/heartbeat", response_model=HeartbeatResponse, response_model_exclude_none=True)
    async def heartbeat(request: Request) -> dict[str, Any]:
        p = await b.principal(request, gate=None)
        try:
            hb = await b.control.attempt(p.run_id, p.attempt, "heartbeat", {})
            cancel = bool(hb["cancel_requested"])
        except ApiError as exc:
            if exc.code != "RUN_CANCELLED":
                raise
            cancel = True
        if cancel:
            b.control.forget_status(p.run_id)
        out: dict[str, Any] = {"cancel_requested": cancel}
        refreshed = refresh_if_needed(b.settings.run_token_key, p.claims)
        if refreshed:
            out["run_token"] = refreshed
        return out

    @router.post("/events", response_model=EventsResponse)
    async def events(body: _EventsRequest, request: Request) -> dict[str, Any]:
        p = await b.principal(request, "allow_cancelling")
        rejected: list[dict[str, Any]] = []
        forward: list[dict[str, Any]] = []
        for ev in body.events:
            if ev.type not in AGENT_EVENT_TYPES:
                rejected.append(
                    {
                        "client_event_id": ev.client_event_id,
                        "code": "EVENT_TYPE_NOT_ALLOWED",
                        "message": f"agents may not send '{ev.type}' events",
                    }
                )
            else:
                forward.append(ev.model_dump(mode="json"))
        accepted = 0
        if forward:
            res = await b.control.attempt(p.run_id, p.attempt, "events", {"events": forward})
            accepted = int(res["accepted"])
            rejected.extend(res.get("rejected", []))
        return {"accepted": accepted, "rejected": rejected}

    @router.post("/result", response_model=ResultResponse)
    async def result(body: ResultRequest, request: Request) -> dict[str, Any]:
        p = await b.principal(request, "allow_cancelling")
        res = await b.control.attempt(
            p.run_id, p.attempt, "result", body.model_dump(mode="json", exclude_none=True)
        )
        b.control.forget_status(p.run_id)
        return {"recorded": bool(res["recorded"])}

    # --- llm (05 §3.2) ----------------------------------------------------------------

    @router.post("/llm/chat", response_model=ChatResponse)
    async def llm_chat(body: ChatRequest, request: Request) -> dict[str, Any]:
        p = await b.principal(request)
        if body.profile not in PROFILE_NAMES:
            # No capability can name an unknown profile; answer like the gateway would.
            raise ApiError(
                400,
                "UNKNOWN_PROFILE",
                f"Unknown LLM profile {body.profile!r}",
                {"profile": body.profile},
            )
        p.need(f"llm:{body.profile}")
        if sum(len(m.content) for m in body.messages) > MAX_CHAT_CHARS:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "messages exceed 400,000 characters in total",
                {"errors": [{"path": "/messages", "message": "too long"}]},
            )
        payload = body.model_dump(mode="json")
        payload["profile"] = p.claims.llm_profile_override or body.profile
        payload["metadata"] = {"run_id": p.run_id, "tenant_id": p.claims.tenant_id}
        started = time.monotonic()
        try:
            out: dict[str, Any] = await b.llm.json(
                "POST",
                "/internal/v1/chat",
                json=payload,
                idempotent=False,
                request_id=p.request_id,
            )
        except ApiError as exc:
            usage = exc.details.get("usage") if exc.code == "STRUCTURED_OUTPUT_INVALID" else None
            if usage and (usage.get("input_tokens") or usage.get("output_tokens")):
                await _report_llm(b, p, payload["profile"], exc.details, usage, started)
            raise
        await _report_llm(b, p, payload["profile"], out, out["usage"], started)
        return {
            "content": out["content"],
            "parsed": out.get("parsed"),
            "model": out["model"],
            "usage": out["usage"],
            "cost_micros": out["cost_micros"],
        }

    # --- tools (05 §3.3) --------------------------------------------------------------

    @router.get("/tools", response_model=ToolsListResponse)
    async def list_tools(request: Request) -> dict[str, Any]:
        p = await b.principal(request)
        return {"items": [t.model_dump(mode="json") for t in b.executor.visible_tools(p)]}

    @router.post("/tools/{tool}", response_model=ToolCallResponse)
    async def call_tool(tool: str, body: ToolCallRequest, request: Request) -> dict[str, Any]:
        p = await b.principal(request)
        return await b.executor.call(p, tool, body.args, body.idempotency_key)

    # --- human (05 §3.4) --------------------------------------------------------------

    @router.post("/human/requests", response_model=HumanRequestResponse)
    async def human_create(body: HumanRequestCreate, request: Request) -> dict[str, Any]:
        p = await b.principal(request)
        p.need("input:ask")
        if body.key.startswith("policy:"):
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "Keys starting with 'policy:' are reserved",
                {"errors": [{"path": "/key", "message": "reserved prefix"}]},
            )
        payload = body.model_dump(mode="json", by_alias=True, exclude_none=True)
        payload.update(attempt=p.attempt, kind="agent")
        created = await b.control.create_input_request(p.run_id, payload)
        return _human(created)

    @router.get("/human/requests/{request_id}", response_model=HumanRequestResponse)
    async def human_get(
        request_id: str, request: Request, wait: int = Query(0, ge=0, le=25)
    ) -> dict[str, Any]:
        # Without `input:ask` an agent can only have policy approvals in its run (it cannot
        # create agent questions), and control-api scopes the lookup to this run, so the
        # "own policy requests" exception of 05 §3.4 needs no extra check.
        p = await b.principal(request)
        return _human(await b.control.wait_input_request(p.run_id, request_id, wait))

    # --- actions (05 §3.5) ------------------------------------------------------------

    def _claim_token(value: str | None) -> str:
        if not value or len(value) > 128:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "X-Claim-Token header is required",
                {"errors": [{"path": "/headers/X-Claim-Token", "message": "missing"}]},
            )
        return value

    @router.post(
        "/actions/claim", response_model=None, responses={200: {"model": ActionsClaimResponse}}
    )
    async def actions_claim(
        body: ActionsClaimRequest,
        request: Request,
        x_claim_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        p = await b.principal(request)
        return await b.control.action(
            p.run_id,
            "claim",
            {"attempt": p.attempt, "key": body.key, "claim_token": _claim_token(x_claim_token)},
        )

    @router.post("/actions/complete", response_model=ActionsCompleteResponse)
    async def actions_complete(
        body: _ActionsCompleteRequest,
        request: Request,
        x_claim_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        p = await b.principal(request)
        return await b.control.action(
            p.run_id,
            "complete",
            {
                "attempt": p.attempt,
                "key": body.key,
                "claim_token": _claim_token(x_claim_token),
                "result": body.result,
                "force": body.force,
            },
        )

    # --- knowledge (05 §3.6, P2) ------------------------------------------------------

    @router.post("/knowledge/search", response_model=KnowledgeSearchResponse)
    async def knowledge_search(body: KnowledgeSearchRequest, request: Request) -> dict[str, Any]:
        p = await b.principal(request)
        p.need("knowledge:search")
        res = await b.control.knowledge_search(
            {
                "installation_id": p.claims.installation_id,
                "query": body.query,
                "top_k": max(1, min(10, body.top_k)),
            }
        )
        return {
            "passages": [
                {k: x[k] for k in ("ref", "document_name", "text", "score")}
                for x in res["passages"]
            ]
        }

    # --- agents (05 §3.6, P3) ---------------------------------------------------------

    @router.post("/agents/start", response_model=AgentsStartResponse)
    async def agents_start(body: AgentsStartRequest) -> AgentsStartResponse:
        """P3."""
        not_implemented()

    @router.get("/agents/runs/{run_id}", response_model=AgentsRunStatusResponse)
    async def agents_run_status(run_id: str, wait: int = 0) -> AgentsRunStatusResponse:
        """P3."""
        not_implemented()

    return router


async def _report_llm(
    b: Broker,
    p: Principal,
    profile: str,
    out: dict[str, Any],
    usage: dict[str, Any],
    started: float,
) -> None:
    await b.control.report_llm_usage(
        {
            "run_id": p.run_id,
            "attempt": p.attempt,
            "profile": profile,
            "provider": str(out.get("provider", "unknown")),
            "model": str(out.get("model", "unknown")),
            "input_tokens": int(usage.get("input_tokens", 0)),
            "output_tokens": int(usage.get("output_tokens", 0)),
            "cost_micros": int(out.get("cost_micros", 0)),
            "latency_ms": int(out.get("latency_ms") or (time.monotonic() - started) * 1000),
        }
    )


def _human(req: dict[str, Any]) -> dict[str, Any]:
    return {k: req.get(k) for k in ("id", "state", "answer", "deadline_at")}


def _internal_router(
    settings: Settings, catalog: ToolCatalog, vault: Vault | None = None
) -> APIRouter:
    router = APIRouter(
        prefix="/internal/v1",
        tags=["internal"],
        dependencies=[Depends(internal_token_dependency(settings.internal_token))],
    )

    @router.post("/run-tokens", response_model=RunTokenResponse)
    async def mint_run_token(body: RunTokenRequest) -> dict[str, Any]:
        token, exp = mint_for_run(
            settings.run_token_key,
            run_id=str(body.run_id),
            attempt=body.attempt,
            tenant_id=str(body.tenant_id),
            installation_id=str(body.installation_id),
            agent_version_id=str(body.agent_version_id),
            agent_slug=body.agent_slug,
            mode=body.mode,
            capabilities=body.capabilities,
            ttl_s=body.ttl_s,
            llm_profile_override=body.llm_profile_override,
        )
        verify(settings.run_token_key, token)  # self-check: never hand out an unusable token
        expires = datetime.fromtimestamp(exp, UTC).isoformat().replace("+00:00", "Z")
        return {"token": token, "expires_at": expires}

    @router.post("/secrets", response_model=SecretsResponse)
    async def encrypt_secret(body: SecretsRequest) -> SecretsResponse:
        """P2 (vault)."""
        if vault is None:
            raise ApiError(501, "NOT_IMPLEMENTED", "The vault is not configured")
        return await vault.encrypt_and_verify(body)

    @router.get("/tools", response_model=ToolsResponse)
    async def tools_view() -> dict[str, Any]:
        return {"items": [t.model_dump(mode="json") for t in catalog.tools]}

    return router


def build_vault(settings: Settings) -> Vault | None:
    """The vault, when `AM_BROKER_MASTER_KEYS` is set (P2); otherwise None."""
    if not settings.broker_master_keys.strip():
        return None
    return Vault(
        settings.broker_master_keys,
        settings.broker_active_key_version,
        stripe_api_base=settings.stripe_api_base,
    )


def create_app(
    settings: Settings | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    live: LiveBackend | None = None,
) -> FastAPI:
    """Agent-facing app on port 8100: `/sdk/v1/*` and (P3) `/mcp`."""
    settings = settings or Settings()
    if live is None:
        vault = build_vault(settings)
        live = LiveStripe(vault, api_base=settings.stripe_api_base) if vault else None
    broker = Broker(settings, live=live, transport=transport)

    app = create_base_app(service_name=settings.service_name, version=__version__)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await broker.aclose()

    app.router.lifespan_context = lifespan
    app.state.broker = broker
    app.include_router(_sdk_router(broker))
    app.middleware("http")(rate_limit_middleware(settings.rate_limit_per_s))
    return app


def create_internal_app(settings: Settings | None = None, *, vault: Vault | None = None) -> FastAPI:
    """Platform-only app on port 8101: `/internal/v1/*` (run tokens, secrets)."""
    settings = settings or Settings()
    vault = vault or build_vault(settings)
    app = create_base_app(service_name=f"{settings.service_name}-internal", version=__version__)
    app.include_router(_internal_router(settings, load_catalog(settings), vault))
    return app
