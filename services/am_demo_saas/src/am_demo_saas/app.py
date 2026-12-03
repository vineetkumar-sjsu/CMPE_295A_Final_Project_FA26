"""demo-saas app: `/admin/v1`, `/tools/v1` and the read-only `/ui`. docs/plan/06 §3.4."""

from typing import NoReturn

from am_common.app import create_base_app
from am_common.errors import ApiError
from am_contracts.demo_saas import (
    DatasetDocumentsResponse,
    DatasetsListResponse,
    SimulateNewTicketRequest,
    SimulateNewTicketResponse,
    ToolInvokeRequest,
    ToolInvokeResponse,
    WorkspaceCreateRequest,
    WorkspaceCreateResponse,
    WorkspaceResetRequest,
    WorkspaceState,
    WorkspaceWebhookRequest,
)
from fastapi import APIRouter, FastAPI
from fastapi.responses import HTMLResponse

from am_demo_saas import __version__
from am_demo_saas.settings import Settings


def not_implemented() -> NoReturn:
    raise ApiError(501, "NOT_IMPLEMENTED", "Not implemented yet (see docs/plan/06 §3)")


def _admin_router() -> APIRouter:
    router = APIRouter(prefix="/admin/v1", tags=["admin"])

    @router.post("/workspaces", response_model=WorkspaceCreateResponse)
    async def create_workspace(body: WorkspaceCreateRequest) -> WorkspaceCreateResponse:
        not_implemented()

    @router.get("/workspaces/{workspace_id}/state", response_model=WorkspaceState)
    async def get_workspace_state(workspace_id: str) -> WorkspaceState:
        not_implemented()

    @router.put("/workspaces/{workspace_id}/state", status_code=204)
    async def put_workspace_state(workspace_id: str, body: WorkspaceState) -> None:
        not_implemented()

    @router.post("/workspaces/{workspace_id}/reset", status_code=204)
    async def reset_workspace(workspace_id: str, body: WorkspaceResetRequest) -> None:
        not_implemented()

    @router.delete("/workspaces/{workspace_id}", status_code=204)
    async def delete_workspace(workspace_id: str) -> None:
        not_implemented()

    @router.put("/workspaces/{workspace_id}/webhook", status_code=204)
    async def set_webhook(workspace_id: str, body: WorkspaceWebhookRequest) -> None:
        not_implemented()

    @router.post(
        "/workspaces/{workspace_id}/simulate/new-ticket",
        response_model=SimulateNewTicketResponse,
        status_code=201,
    )
    async def simulate_new_ticket(
        workspace_id: str, body: SimulateNewTicketRequest
    ) -> SimulateNewTicketResponse:
        not_implemented()

    @router.get("/datasets", response_model=DatasetsListResponse)
    async def list_datasets() -> DatasetsListResponse:
        not_implemented()

    @router.get("/datasets/{name}/documents", response_model=DatasetDocumentsResponse)
    async def dataset_documents(name: str) -> DatasetDocumentsResponse:
        not_implemented()

    return router


def _tools_router() -> APIRouter:
    router = APIRouter(prefix="/tools/v1", tags=["tools"])

    @router.post("/{workspace_id}/{tool}", response_model=ToolInvokeResponse)
    async def invoke_tool(
        workspace_id: str, tool: str, body: ToolInvokeRequest
    ) -> ToolInvokeResponse:
        not_implemented()

    return router


def _ui_router() -> APIRouter:
    router = APIRouter(prefix="/ui", tags=["ui"])

    @router.get("/workspaces/{workspace_id}", response_class=HTMLResponse)
    async def workspace_ui(workspace_id: str, sig: str | None = None) -> HTMLResponse:
        not_implemented()

    @router.post("/workspaces/{workspace_id}/new-ticket", response_class=HTMLResponse)
    async def workspace_ui_new_ticket(workspace_id: str) -> HTMLResponse:
        not_implemented()

    return router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    app = create_base_app(service_name=settings.service_name, version=__version__)
    app.include_router(_admin_router())
    app.include_router(_tools_router())
    app.include_router(_ui_router())
    return app
