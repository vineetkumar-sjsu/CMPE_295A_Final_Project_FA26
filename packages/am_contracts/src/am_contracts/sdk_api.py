"""Wire models for `/sdk/v1` (owner: SP; docs/plan/05 §3, 02 §3).

These are the request/response bodies the agent SDK (NG) and the broker (SP) exchange.
Requests use `extra="forbid"`; responses use `extra="ignore"` (forward compatibility).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

# --- 3.1 Lifecycle -----------------------------------------------------------------------


class HandshakeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protocol: Literal["v1"]
    sdk_version: str
    agent_slug: str


class RunInfo(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: UUID
    attempt: int
    trigger: str
    installation_id: UUID
    agent_slug: str
    agent_version: str
    created_at: datetime
    parent_run_id: UUID | None = None
    input: dict[str, Any] | None = None


class RunLimits(BaseModel):
    model_config = ConfigDict(extra="ignore")

    active_timeout_s: int
    max_input_wait_s: int
    active_seconds_used: int


class HandshakeResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    run: RunInfo
    config: dict[str, Any]
    mode: Literal["ready_to_use", "configurable"]
    capabilities: list[str]
    limits: RunLimits
    heartbeat_interval_s: int = 10
    server_time: datetime


class HeartbeatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HeartbeatResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    cancel_requested: bool
    run_token: str | None = None


class AgentEventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_event_id: Annotated[str, Field(min_length=1, max_length=64)]
    type: Literal["log", "progress", "metric", "artifact"]
    occurred_at: datetime
    payload: dict[str, Any]


class EventsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: Annotated[list[AgentEventIn], Field(min_length=1, max_length=200)]


class EventRejection(BaseModel):
    model_config = ConfigDict(extra="ignore")

    client_event_id: str
    code: str
    message: str


class EventsResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    accepted: int
    rejected: list[EventRejection]


class ResultError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: Annotated[str, Field(max_length=2000)]
    retryable: bool


class ResultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["succeeded", "failed"]
    result: dict[str, Any] | None = None
    error: ResultError | None = None


class ResultResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    recorded: bool


# --- 3.2 LLM ------------------------------------------------------------------------------


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: str
    messages: Annotated[list[ChatMessage], Field(min_length=1, max_length=100)]
    response_schema: dict[str, Any] | None = None
    max_tokens: Annotated[int, Field(ge=1, le=8192)] = 1024
    temperature: Annotated[float, Field(ge=0, le=1)] = 0.2


class ChatUsage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    input_tokens: int
    output_tokens: int


class ChatResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    content: str
    parsed: dict[str, Any] | None = None
    model: str
    usage: ChatUsage
    cost_micros: int


# --- 3.3 Tools ------------------------------------------------------------------------------


class ToolCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    args: dict[str, Any]
    idempotency_key: Annotated[str | None, Field(pattern=r"^[A-Za-z0-9_.:\-]{1,128}$")] = None


class ToolCallResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    result: dict[str, Any]
    tool_call_id: UUID


# --- 3.4 Human questions --------------------------------------------------------------------


class PreviewTextBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["text"] = "text"
    text: Annotated[str, Field(max_length=4000)]


class PreviewKvItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    value: str


class PreviewKvBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["kv"] = "kv"
    items: Annotated[list[PreviewKvItem], Field(max_length=30)]


class PreviewTableBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["table"] = "table"
    columns: Annotated[list[str], Field(max_length=8)]
    rows: Annotated[list[list[str]], Field(max_length=50)]


class PreviewEvidenceBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["evidence"] = "evidence"
    source: str
    ref: str
    text: Annotated[str, Field(max_length=4000)]


PreviewBlock = PreviewTextBlock | PreviewKvBlock | PreviewTableBlock | PreviewEvidenceBlock


class Preview(BaseModel):
    """docs/plan/07 §3.4. Max 10 blocks, total serialized <= 32 KiB (checked by the caller)."""

    model_config = ConfigDict(extra="forbid")

    blocks: Annotated[list[PreviewBlock], Field(max_length=10)]


class HumanRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    key: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:\-]{1,128}$")]
    title: str
    prompt: str
    schema_: dict[str, Any] = Field(alias="schema")
    preview: Preview | None = None
    consequence: str | None = None
    timeout_s: int = 86400


InputRequestState = Literal["open", "answered", "expired", "cancelled"]


class HumanRequestResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: UUID
    state: InputRequestState
    answer: dict[str, Any] | None = None
    deadline_at: datetime


# --- 3.5 Actions ----------------------------------------------------------------------------


class ActionsClaimRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: Annotated[str, Field(min_length=1, max_length=128)]


class ActionsClaimResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: Literal["claimed", "completed", "in_doubt"]
    result: dict[str, Any] | None = None


class ActionsCompleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: Annotated[str, Field(min_length=1, max_length=128)]
    result: dict[str, Any]
    force: bool = False


class ActionsCompleteResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: Literal["completed"]


# --- 3.6 Knowledge (P2) and agents (P3) -----------------------------------------------------


class KnowledgeSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Annotated[str, Field(min_length=1, max_length=2000)]
    top_k: int = 5


class KnowledgePassage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ref: str
    document_name: str
    text: str
    score: float


class KnowledgeSearchResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    passages: list[KnowledgePassage]


class AgentsStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_slug: str
    key: str
    input: dict[str, Any] | None = None


class AgentsStartResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    run_id: UUID
    state: str
    created: bool


class AgentsRunStatusResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    state: str
    result: dict[str, Any] | None = None
    error: ResultError | None = None


# --- Tool descriptor list (GET /sdk/v1/tools) -----------------------------------------------


class ToolsListResponse(BaseModel):
    """`{items: [ToolDescriptor]}`, restricted to tools in the caller's capabilities."""

    model_config = ConfigDict(extra="ignore")

    items: list[dict[str, Any]]
