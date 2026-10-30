"""demo-saas app: `/admin/v1`, `/tools/v1` and the read-only `/ui`. docs/plan/06 §3.4."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, quote

import httpx
import structlog
from am_common.app import create_base_app
from am_common.auth import internal_token_dependency
from am_common.errors import ApiError
from am_contracts.demo_saas import (
    DatasetDocumentsResponse,
    DatasetsListResponse,
    SimulateNewTicketRequest,
    SimulateNewTicketResponse,
    Ticket,
    ToolInvokeRequest,
    ToolInvokeResponse,
    WorkspaceCreateRequest,
    WorkspaceCreateResponse,
    WorkspaceResetRequest,
    WorkspaceState,
    WorkspaceWebhookRequest,
)
from demo_saas_core import ToolError, Workspace, datasets
from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from am_demo_saas import __version__
from am_demo_saas.settings import Settings
from am_demo_saas.store import WorkspaceStore
from am_demo_saas.ui import render_workspace

log = structlog.get_logger()


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def ui_signature(workspace_id: str, internal_token: str) -> str:
    """`?sig=` for the staging UI: hex HMAC-SHA256 of the workspace id (06 §3.4)."""
    return hmac.new(internal_token.encode(), workspace_id.encode(), hashlib.sha256).hexdigest()


def _workspace_from(body: WorkspaceCreateRequest, workspace_id: str | None = None) -> Workspace:
    try:
        if body.state is not None:
            ws = Workspace.from_state(body.state.model_dump(mode="json"))
        else:
            ws = Workspace.from_dataset(body.dataset, workspace_id=workspace_id)
        if body.patch:
            ws.apply_patch(body.patch)
    except ToolError as exc:
        raise ApiError(422, "VALIDATION_FAILED", exc.message) from exc
    return ws


def _new_ticket(ws: Workspace, req: SimulateNewTicketRequest) -> dict[str, Any]:
    """Append a customer ticket the way an inbound email would create it."""
    state = ws.state()
    numbers = [int(t["id"][2:]) for t in state["tickets"] if t["id"][2:].isdigit()]
    ticket_id = f"t-{max(numbers, default=1000) + 1}"
    email = req.requester_email.strip()
    customer = next((c for c in state["customers"] if c["email"].lower() == email.lower()), None)
    now = _iso(datetime.now(UTC))
    ticket = Ticket.model_validate(
        {
            "id": ticket_id,
            "subject": req.subject,
            "body": req.body,
            "requester_email": email,
            "requester_name": req.requester_name or (customer or {}).get("name") or email,
            "customer_id": customer["id"] if customer else None,
            "status": "open",
            "priority": req.priority,
            "created_at": now,
            "updated_at": now,
        }
    ).model_dump(mode="json")
    ws.apply_patch({"tickets": [ticket]})
    return ticket


async def _deliver_webhook(
    timeout_s: float, workspace_id: str, webhook: dict[str, str], ticket: dict[str, Any]
) -> None:
    """POST `ticket.created`; a failure is logged and never retried (06 §3.4)."""
    body = json.dumps(
        {"type": "ticket.created", "workspace_id": workspace_id, "ticket": ticket},
        separators=(",", ":"),
    ).encode()
    sig = hmac.new(webhook["secret"].encode(), body, hashlib.sha256).hexdigest()
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            r = await client.post(
                webhook["url"],
                content=body,
                headers={"Content-Type": "application/json", "X-AM-Signature": f"sha256={sig}"},
            )
        if r.status_code >= 400:
            log.warning("webhook.rejected", workspace_id=workspace_id, status=r.status_code)
    except httpx.HTTPError as exc:
        log.warning("webhook.failed", workspace_id=workspace_id, error=str(exc))


async def _simulate(
    store: WorkspaceStore, timeout_s: float, workspace_id: str, req: SimulateNewTicketRequest
) -> dict[str, Any]:
    async with store.mutate(workspace_id) as ws:
        ticket = _new_ticket(ws, req)
        webhook = ws.state().get("webhook")
    if webhook:
        await _deliver_webhook(timeout_s, workspace_id, webhook, ticket)
    return ticket


def _admin_router(store: WorkspaceStore, settings: Settings) -> APIRouter:
    router = APIRouter(
        prefix="/admin/v1",
        tags=["admin"],
        dependencies=[Depends(internal_token_dependency(settings.internal_token))],
    )

    @router.post("/workspaces", response_model=WorkspaceCreateResponse, status_code=201)
    async def create_workspace(body: WorkspaceCreateRequest) -> WorkspaceCreateResponse:
        ws = _workspace_from(body)
        if body.state is not None and store.exists(ws.workspace_id):
            raise ApiError(
                409, "CONFLICT", "Workspace already exists", {"workspace_id": ws.workspace_id}
            )
        return WorkspaceCreateResponse(workspace_id=await store.create(ws))

    @router.get("/workspaces/{workspace_id}/state", response_model=WorkspaceState)
    async def get_workspace_state(workspace_id: str) -> dict[str, Any]:
        return (await store.read(workspace_id)).state()

    @router.put("/workspaces/{workspace_id}/state", status_code=204)
    async def put_workspace_state(workspace_id: str, body: WorkspaceState) -> None:
        if body.workspace_id != workspace_id:
            raise ApiError(
                422,
                "VALIDATION_FAILED",
                "state.workspace_id must match the path",
                {"field": "/workspace_id"},
            )
        await store.replace(workspace_id, Workspace.from_state(body.model_dump(mode="json")))

    @router.post("/workspaces/{workspace_id}/reset", status_code=204)
    async def reset_workspace(workspace_id: str, body: WorkspaceResetRequest) -> None:
        ws = _workspace_from(WorkspaceCreateRequest(dataset=body.dataset), workspace_id)
        await store.replace(workspace_id, ws)

    @router.delete("/workspaces/{workspace_id}", status_code=204)
    async def delete_workspace(workspace_id: str) -> None:
        await store.delete(workspace_id)

    @router.put("/workspaces/{workspace_id}/webhook", status_code=204)
    async def set_webhook(workspace_id: str, body: WorkspaceWebhookRequest) -> None:
        await store.call(workspace_id, lambda ws: ws.set_webhook(body.url, body.secret))

    @router.post(
        "/workspaces/{workspace_id}/simulate/new-ticket",
        response_model=SimulateNewTicketResponse,
        status_code=201,
    )
    async def simulate_new_ticket(
        workspace_id: str, body: SimulateNewTicketRequest
    ) -> dict[str, Any]:
        return {"ticket": await _simulate(store, settings.webhook_timeout_s, workspace_id, body)}

    @router.get("/datasets", response_model=DatasetsListResponse)
    async def list_datasets() -> dict[str, Any]:
        return {"items": datasets.list_datasets()}

    @router.get("/datasets/{name}/documents", response_model=DatasetDocumentsResponse)
    async def dataset_documents(name: str) -> dict[str, Any]:
        try:
            return {"documents": datasets.documents(name)}
        except KeyError:
            raise ApiError(404, "NOT_FOUND", "Dataset not found", {"dataset": name}) from None

    return router


def _tools_router(store: WorkspaceStore, token: str) -> APIRouter:
    router = APIRouter(
        prefix="/tools/v1", tags=["tools"], dependencies=[Depends(internal_token_dependency(token))]
    )

    @router.post("/{workspace_id}/{tool}", response_model=ToolInvokeResponse)
    async def invoke_tool(workspace_id: str, tool: str, body: ToolInvokeRequest) -> dict[str, Any]:
        try:
            result = await store.call(
                workspace_id, lambda ws: ws.call_tool(tool, body.args, body.idempotency_key)
            )
        except ToolError as exc:
            raise ApiError(
                404 if exc.code == "NOT_FOUND" else 422,
                "TOOL_ERROR",
                exc.message,
                {"tool_code": exc.code, "tool": tool},
            ) from exc
        return {"result": result}

    return router


def _ui_router(store: WorkspaceStore, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/ui", tags=["ui"])

    def check_sig(workspace_id: str, sig: str | None) -> None:
        # Dev: open. Staging: the link control-api puts in `sandbox_url` carries `?sig=`.
        if settings.env != "staging":
            return
        expected = ui_signature(workspace_id, settings.internal_token)
        if not sig or not hmac.compare_digest(sig, expected):
            raise ApiError(403, "FORBIDDEN", "Invalid or missing sandbox link signature")

    @router.get("/workspaces/{workspace_id}", response_class=HTMLResponse)
    async def workspace_ui(
        workspace_id: str, sig: str | None = None, tab: str = "tickets"
    ) -> HTMLResponse:
        check_sig(workspace_id, sig)
        ws = await store.read(workspace_id)
        return HTMLResponse(render_workspace(ws.state(), tab, sig))

    @router.post("/workspaces/{workspace_id}/new-ticket", response_class=HTMLResponse)
    async def workspace_ui_new_ticket(
        workspace_id: str, request: Request, sig: str | None = None
    ) -> Response:
        check_sig(workspace_id, sig)
        form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
        try:
            req = SimulateNewTicketRequest(
                subject=form.get("subject", ""),
                body=form.get("body", ""),
                requester_email=form.get("requester_email", ""),
                requester_name=form.get("requester_name") or None,
            )
        except ValueError as exc:
            raise ApiError(422, "VALIDATION_FAILED", str(exc)) from exc
        if not (req.subject.strip() and req.body.strip() and req.requester_email.strip()):
            raise ApiError(
                422, "VALIDATION_FAILED", "subject, body and requester_email are required"
            )
        await _simulate(store, settings.webhook_timeout_s, workspace_id, req)
        # Post/redirect/get, relative to /…/workspaces/{id}/new-ticket so it also works
        # behind the proxy's /sandbox prefix.
        target = f"../{quote(workspace_id)}" + (f"?sig={quote(sig)}" if sig else "")
        return RedirectResponse(target, status_code=303)

    return router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    store = WorkspaceStore(settings.data_dir)
    app = create_base_app(service_name=settings.service_name, version=__version__)
    app.state.store = store
    app.include_router(_admin_router(store, settings))
    app.include_router(_tools_router(store, settings.internal_token))
    app.include_router(_ui_router(store, settings))

    return app
