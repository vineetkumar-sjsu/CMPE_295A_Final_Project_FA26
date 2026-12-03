"""Wire models for demo-saas (owner: SP; docs/plan/06 §3, 02 §3).

`WorkspaceState` is the full isolated state of one sandbox workspace (docs/plan/06 §3.1), plus
the admin/v1 and tools/v1 request/response bodies (06 §3.4).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# --- entities (also used standalone by the tool catalog's output_schema shapes) ------------


class Address(BaseModel):
    model_config = ConfigDict(extra="ignore")

    country: str
    state: str | None = None
    postal_code: str | None = None


class Customer(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    email: str
    name: str
    address: Address | None = None
    created_at: datetime


class Charge(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    customer_id: str
    amount_cents: int
    currency: Literal["usd"] = "usd"
    description: str
    status: Literal["succeeded"] = "succeeded"
    refunded_cents: int = 0
    created_at: datetime


class Refund(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    charge_id: str
    amount_cents: int
    reason: str
    status: Literal["succeeded"] = "succeeded"
    created_at: datetime


class Ticket(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    subject: str
    body: str
    requester_email: str
    requester_name: str
    customer_id: str | None = None
    status: Literal["open", "pending", "solved", "escalated"] = "open"
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    tags: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class TicketComment(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    ticket_id: str
    author: Literal["customer", "agent"]
    body: str
    created_at: datetime


class Price(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    product_id: str
    unit_amount_cents: int
    recurring_interval: Literal["month", "year"] | None = None
    active: bool = True
    created_at: datetime


class Product(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    name: str
    market_key: str
    active: bool = True
    default_price_id: str


class DailySales(BaseModel):
    model_config = ConfigDict(extra="ignore")

    product_id: str
    date: date
    units: int
    revenue_cents: int


class CompetitorPrice(BaseModel):
    model_config = ConfigDict(extra="ignore")

    market_key: str
    competitor: str
    unit_amount_cents: int
    observed_at: datetime


class Review(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    market_key: str
    rating: Annotated[int, Field(ge=1, le=5)]
    text: str
    created_at: datetime


class PendingInvoiceItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    customer_id: str
    description: str
    amount_cents: int
    created_at: datetime
    invoice_id: str | None = None


class Invoice(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    customer_id: str
    status: Literal["draft", "open"]
    tax_rate_bps: int
    subtotal_cents: int
    tax_cents: int
    total_cents: int
    memo: str | None = None
    item_ids: list[str] = Field(default_factory=list)
    created_at: datetime
    finalized_at: datetime | None = None


class FaqDocument(BaseModel):
    model_config = ConfigDict(extra="ignore")

    filename: str
    content: str


class WebhookConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    url: str
    secret: str


class EventLogEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    at: datetime
    tool: str
    args: dict[str, Any]
    result_summary: str


class WorkspaceState(BaseModel):
    """The full isolated state of one sandbox workspace (docs/plan/06 §3.1)."""

    model_config = ConfigDict(extra="ignore")

    workspace_id: str
    dataset: str
    created_at: datetime
    tickets: list[Ticket] = Field(default_factory=list)
    ticket_comments: list[TicketComment] = Field(default_factory=list)
    customers: list[Customer] = Field(default_factory=list)
    charges: list[Charge] = Field(default_factory=list)
    refunds: list[Refund] = Field(default_factory=list)
    products: list[Product] = Field(default_factory=list)
    prices: list[Price] = Field(default_factory=list)
    daily_sales: list[DailySales] = Field(default_factory=list)
    competitor_prices: list[CompetitorPrice] = Field(default_factory=list)
    reviews: list[Review] = Field(default_factory=list)
    pending_invoice_items: list[PendingInvoiceItem] = Field(default_factory=list)
    invoices: list[Invoice] = Field(default_factory=list)
    faq_documents: list[FaqDocument] = Field(default_factory=list)
    idempotency: dict[str, dict[str, Any]] = Field(default_factory=dict)
    webhook: WebhookConfig | None = None
    event_log: list[EventLogEntry] = Field(default_factory=list)


# --- admin/v1 ---------------------------------------------------------------------------


class WorkspaceCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: str = "default"
    state: WorkspaceState | None = None
    patch: dict[str, Any] | None = None


class WorkspaceCreateResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    workspace_id: str


class WorkspaceResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: str = "default"


class WorkspaceWebhookRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str
    secret: str


class SimulateNewTicketRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str
    body: str
    requester_email: str
    requester_name: str | None = None
    priority: Literal["low", "normal", "high", "urgent"] = "normal"


class SimulateNewTicketResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ticket: Ticket


class DatasetDescriptor(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    description: str


class DatasetsListResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    items: list[DatasetDescriptor]


class DatasetDocumentsResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    documents: list[FaqDocument]


# --- tools/v1 ---------------------------------------------------------------------------


class ToolInvokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    args: dict[str, Any]
    idempotency_key: str | None = None


class ToolInvokeResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    result: dict[str, Any]


class WebhookTicketCreatedPayload(BaseModel):
    """Body of `POST {webhook.url}` on `simulate/new-ticket` (docs/plan/06 §3.4)."""

    model_config = ConfigDict(extra="ignore")

    type: Literal["ticket.created"] = "ticket.created"
    workspace_id: str
    ticket: Ticket


class UiNewTicketForm(BaseModel):
    """Form fields for `POST /ui/workspaces/{id}/new-ticket` (demo convenience button)."""

    model_config = ConfigDict(extra="ignore")

    subject: str
    body: str
    requester_email: str
    requester_name: str | None = None


class WorkspaceSummary(BaseModel):
    """Convenience projection, e.g. for the control-api `backends/{connector}` response."""

    model_config = ConfigDict(extra="ignore")

    workspace_id: str
    sandbox_url: str | None = None
