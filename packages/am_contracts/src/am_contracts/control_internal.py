"""Internal control-api models: every `/internal/v1` body (owner: VK, docs/plan/04 §3)."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import ConfigDict, Field

from am_contracts.common import (
    DeliveryMode,
    InputRequestKind,
    InputRequestState,
    RequestModel,
    ResponseModel,
    RunState,
    Trigger,
)

KEY_PATTERN = r"^[A-Za-z0-9_.:\-]{1,128}$"

# ---------------------------------------------------------------- attempts (§3.1)


class AttemptStartRequest(RequestModel):
    sdk_version: str = Field(min_length=1, max_length=64)
    protocol: Literal["v1"]


class AttemptRunInfo(ResponseModel):
    id: UUID
    attempt: int
    trigger: Trigger
    installation_id: UUID
    tenant_id: UUID
    agent_slug: str
    agent_version: str
    created_at: datetime
    parent_run_id: UUID | None
    input: dict[str, Any] | None


class AttemptLimits(ResponseModel):
    active_timeout_s: int
    max_input_wait_s: int
    active_seconds_used: int


class AttemptStartResponse(ResponseModel):
    run: AttemptRunInfo
    config: dict[str, Any]
    mode: DeliveryMode
    limits: AttemptLimits


class HeartbeatRequest(RequestModel):
    pass


class HeartbeatResponse(ResponseModel):
    cancel_requested: bool


class AgentEventIn(RequestModel):
    client_event_id: str = Field(min_length=1, max_length=64)
    type: str
    occurred_at: datetime
    payload: dict[str, Any]


class EventsRequest(RequestModel):
    events: list[AgentEventIn] = Field(min_length=1, max_length=200)


class RejectedEvent(ResponseModel):
    client_event_id: str
    code: str
    message: str


class EventsResponse(ResponseModel):
    accepted: int
    rejected: list[RejectedEvent]


class ResultError(RequestModel):
    code: str = Field(min_length=1, max_length=64)
    message: str = Field(max_length=2000)
    retryable: bool = False


class ResultRequest(RequestModel):
    status: Literal["succeeded", "failed"]
    result: dict[str, Any] | None = None
    error: ResultError | None = None


class ResultResponse(ResponseModel):
    recorded: bool
    state: RunState


class RunStatusResponse(ResponseModel):
    state: RunState
    current_attempt: int
    cancel_requested: bool
    installation_enabled: bool
    installation_id: UUID
    tenant_id: UUID


# ---------------------------------------------------------------- input requests & actions (§3.2)


class InputRequestCreate(RequestModel):
    attempt: int = Field(ge=1)
    kind: InputRequestKind
    key: str = Field(pattern=KEY_PATTERN)
    title: str = Field(min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=4000)
    schema_: dict[str, Any] = Field(alias="schema")
    preview: dict[str, Any] | None = None
    consequence: str | None = Field(default=None, max_length=500)
    timeout_s: int = Field(ge=1, le=86400)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class InputRequestCreated(ResponseModel):
    id: UUID
    state: InputRequestState
    answer: dict[str, Any] | None
    deadline_at: datetime
    created: bool


class InputRequestStatus(ResponseModel):
    id: UUID
    state: InputRequestState
    answer: dict[str, Any] | None
    deadline_at: datetime


class ActionClaimRequest(RequestModel):
    attempt: int = Field(ge=1)
    key: str = Field(pattern=KEY_PATTERN)
    claim_token: str = Field(min_length=1, max_length=128)


class ActionClaimResponse(ResponseModel):
    status: Literal["claimed", "completed", "in_doubt"]
    result: Any = None


class ActionCompleteRequest(RequestModel):
    attempt: int = Field(ge=1)
    key: str = Field(pattern=KEY_PATTERN)
    claim_token: str = Field(min_length=1, max_length=128)
    result: Any = None
    force: bool = False


class ActionCompleteResponse(ResponseModel):
    status: Literal["completed"]


# ---------------------------------------------------------------- usage, tool calls (§3.3)


class LlmUsageIn(RequestModel):
    run_id: UUID
    attempt: int = Field(ge=1)
    profile: str
    provider: str
    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_micros: int = Field(ge=0)
    latency_ms: int = Field(ge=0)


Decision = Literal["allow", "approved", "deny", "pending", "rejected"]
ToolCallStatus = Literal["reserved", "in_doubt", "ok", "error", "not_executed"]
Backend = Literal["sandbox", "live", "local"]


class ToolCallIn(RequestModel):
    run_id: UUID
    attempt: int = Field(ge=1)
    tool: str
    side_effect: bool
    backend: Backend
    args_hash: str
    args_redacted: dict[str, Any]
    facts: dict[str, Any] | None = None
    decision: Decision
    status: ToolCallStatus
    error_code: str | None = None
    amount_cents: int | None = None
    idempotency_key: str | None = None
    latency_ms: int | None = None


class ToolCallCreated(ResponseModel):
    tool_call_id: UUID


class ToolCallFinish(RequestModel):
    status: Literal["ok", "error"]
    error_code: str | None = None
    latency_ms: int = Field(ge=0)


class SecretRef(ResponseModel):
    ciphertext_b64: str
    key_version: int
    tenant_id: UUID
    connector: str


class BackendResponse(ResponseModel):
    backend: Backend
    workspace_id: str | None
    secret: SecretRef | None


class PolicyEvaluateRequest(RequestModel):
    run_id: UUID
    attempt: int = Field(ge=1)
    tool: str
    side_effect: Literal[True] = True
    monetary_fact: str | None = None
    facts: dict[str, Any] = Field(default_factory=dict)
    args_hash: str
    effect_hash: str
    args_redacted: dict[str, Any]
    idempotency_key: str
    backend: Backend
    approved_input_request_id: UUID | None = None


class PolicyEvaluateResponse(ResponseModel):
    decision: Literal["allow", "deny", "require_approval"]
    tool_call_id: UUID | None
    reason_code: str | None
    rule_index: int | None
    rule_text: str | None


class KnowledgeSearchRequest(RequestModel):
    installation_id: UUID
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=10)


class KnowledgePassage(ResponseModel):
    ref: str
    document_id: UUID
    document_name: str
    text: str
    score: float


class KnowledgeSearchResponse(ResponseModel):
    passages: list[KnowledgePassage]
