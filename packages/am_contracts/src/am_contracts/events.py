"""Run event types and payloads (owner NG; docs/plan/07 §4).

Envelope (stored and returned by control-api): `{seq, attempt, source, type, payload, occurred_at}`.
Agents may only send `log`, `progress`, `metric` and `artifact` (`AGENT_EVENT_TYPES`); the
agent-side submission model `AgentEventIn` is in `am_contracts.sdk_api` (SP).

Consumers validate a payload with `EVENT_PAYLOAD_MODELS[type].model_validate(payload)`, or
a whole stored event with `RunEventAdapter.validate_python(event)`.
`contracts/schemas/run-event.schema.json` is generated from `RunEvent` (see the tests).

Run states, attempt outcomes and input-request kinds use the shared enums of
`am_contracts.common` (docs/plan/01 §7).
"""

import math
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from am_contracts.common import AttemptOutcome, InputRequestKind, RunState


class EventSource(StrEnum):
    agent = "agent"
    platform = "platform"


class EventType(StrEnum):
    log = "log"
    progress = "progress"
    metric = "metric"
    artifact = "artifact"
    state_changed = "state_changed"
    attempt_started = "attempt_started"
    attempt_finished = "attempt_finished"
    llm_call = "llm_call"
    tool_call = "tool_call"
    input_requested = "input_requested"
    input_answered = "input_answered"
    input_expired = "input_expired"
    input_cancelled = "input_cancelled"
    child_run_started = "child_run_started"  # P3
    child_run_finished = "child_run_finished"  # P3


AGENT_EVENT_TYPES: Final[frozenset[str]] = frozenset({"log", "progress", "metric", "artifact"})
PLATFORM_EVENT_TYPES: Final[frozenset[str]] = (
    frozenset(t.value for t in EventType) - AGENT_EVENT_TYPES
)
ARTIFACT_MEDIA_TYPES: Final[tuple[str, ...]] = (
    "text/plain",
    "text/markdown",
    "application/json",
    "text/csv",
)


class _AgentPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _PlatformPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")


# --- agent payloads ---------------------------------------------------------


class LogPayload(_AgentPayload):
    level: Literal["debug", "info", "warning", "error"]
    message: str = Field(max_length=4000)
    fields: dict[str, Any] = Field(default_factory=dict)


class ProgressPayload(_AgentPayload):
    percent: int | None = Field(default=None, ge=0, le=100)
    message: str = Field(max_length=500)


class MetricPayload(_AgentPayload):
    name: str = Field(min_length=1, max_length=120)
    value: float
    unit: str | None = Field(default=None, max_length=32)

    @field_validator("value")
    @classmethod
    def _finite(cls, v: float) -> float:
        if not math.isfinite(v):
            raise ValueError("value must be finite")
        return v


class ArtifactPayload(_AgentPayload):
    name: str = Field(min_length=1, max_length=200)
    media_type: Literal["text/plain", "text/markdown", "application/json", "text/csv"]
    content: str = Field(max_length=65536)


# --- platform payloads ------------------------------------------------------


class StateChangedPayload(_PlatformPayload):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    from_: RunState | None = Field(alias="from")
    to: RunState
    reason: str | None = None


class AttemptStartedPayload(_PlatformPayload):
    attempt: int = Field(ge=1)


class AttemptFinishedPayload(_PlatformPayload):
    attempt: int = Field(ge=1)
    outcome: AttemptOutcome
    error_code: str | None = None


class LlmCallPayload(_PlatformPayload):
    profile: str
    provider: str
    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_micros: int = Field(ge=0)
    latency_ms: int = Field(ge=0)


class ToolCallPayload(_PlatformPayload):
    tool: str
    decision: Literal["allow", "approved", "deny", "pending", "rejected"]
    status: Literal["reserved", "in_doubt", "ok", "error", "not_executed"]
    error_code: str | None = None
    args_redacted: dict[str, Any]
    backend: Literal["sandbox", "live", "local"]


class InputRequestedPayload(_PlatformPayload):
    input_request_id: str
    key: str
    kind: InputRequestKind
    title: str


class InputAnsweredPayload(_PlatformPayload):
    input_request_id: str
    key: str
    summary: str = Field(description='The choice, or "answered"')


class InputExpiredPayload(_PlatformPayload):
    input_request_id: str
    key: str


class InputCancelledPayload(_PlatformPayload):
    input_request_id: str
    key: str


class ChildRunStartedPayload(_PlatformPayload):
    child_run_id: str
    agent_slug: str
    key: str


class ChildRunFinishedPayload(_PlatformPayload):
    child_run_id: str
    agent_slug: str
    state: RunState


EVENT_PAYLOAD_MODELS: Final[dict[str, type[BaseModel]]] = {
    "log": LogPayload,
    "progress": ProgressPayload,
    "metric": MetricPayload,
    "artifact": ArtifactPayload,
    "state_changed": StateChangedPayload,
    "attempt_started": AttemptStartedPayload,
    "attempt_finished": AttemptFinishedPayload,
    "llm_call": LlmCallPayload,
    "tool_call": ToolCallPayload,
    "input_requested": InputRequestedPayload,
    "input_answered": InputAnsweredPayload,
    "input_expired": InputExpiredPayload,
    "input_cancelled": InputCancelledPayload,
    "child_run_started": ChildRunStartedPayload,
    "child_run_finished": ChildRunFinishedPayload,
}


# --- envelopes --------------------------------------------------------------


class _Envelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    seq: int = Field(ge=1)
    attempt: int | None = Field(ge=1)
    occurred_at: datetime


class _AgentEnvelope(_Envelope):
    source: Literal["agent"]


class _PlatformEnvelope(_Envelope):
    source: Literal["platform"]


class LogEvent(_AgentEnvelope):
    type: Literal["log"]
    payload: LogPayload


class ProgressEvent(_AgentEnvelope):
    type: Literal["progress"]
    payload: ProgressPayload


class MetricEvent(_AgentEnvelope):
    type: Literal["metric"]
    payload: MetricPayload


class ArtifactEvent(_AgentEnvelope):
    type: Literal["artifact"]
    payload: ArtifactPayload


class StateChangedEvent(_PlatformEnvelope):
    type: Literal["state_changed"]
    payload: StateChangedPayload


class AttemptStartedEvent(_PlatformEnvelope):
    type: Literal["attempt_started"]
    payload: AttemptStartedPayload


class AttemptFinishedEvent(_PlatformEnvelope):
    type: Literal["attempt_finished"]
    payload: AttemptFinishedPayload


class LlmCallEvent(_PlatformEnvelope):
    type: Literal["llm_call"]
    payload: LlmCallPayload


class ToolCallEvent(_PlatformEnvelope):
    type: Literal["tool_call"]
    payload: ToolCallPayload


class InputRequestedEvent(_PlatformEnvelope):
    type: Literal["input_requested"]
    payload: InputRequestedPayload


class InputAnsweredEvent(_PlatformEnvelope):
    type: Literal["input_answered"]
    payload: InputAnsweredPayload


class InputExpiredEvent(_PlatformEnvelope):
    type: Literal["input_expired"]
    payload: InputExpiredPayload


class InputCancelledEvent(_PlatformEnvelope):
    type: Literal["input_cancelled"]
    payload: InputCancelledPayload


class ChildRunStartedEvent(_PlatformEnvelope):
    type: Literal["child_run_started"]
    payload: ChildRunStartedPayload


class ChildRunFinishedEvent(_PlatformEnvelope):
    type: Literal["child_run_finished"]
    payload: ChildRunFinishedPayload


RunEvent = Annotated[
    LogEvent
    | ProgressEvent
    | MetricEvent
    | ArtifactEvent
    | StateChangedEvent
    | AttemptStartedEvent
    | AttemptFinishedEvent
    | LlmCallEvent
    | ToolCallEvent
    | InputRequestedEvent
    | InputAnsweredEvent
    | InputExpiredEvent
    | InputCancelledEvent
    | ChildRunStartedEvent
    | ChildRunFinishedEvent,
    Field(discriminator="type"),
]
RunEventAdapter: TypeAdapter[RunEvent] = TypeAdapter(RunEvent)


__all__ = [
    "AGENT_EVENT_TYPES",
    "ARTIFACT_MEDIA_TYPES",
    "EVENT_PAYLOAD_MODELS",
    "PLATFORM_EVENT_TYPES",
    "ArtifactEvent",
    "ArtifactPayload",
    "AttemptFinishedEvent",
    "AttemptFinishedPayload",
    "AttemptStartedEvent",
    "AttemptStartedPayload",
    "ChildRunFinishedEvent",
    "ChildRunFinishedPayload",
    "ChildRunStartedEvent",
    "ChildRunStartedPayload",
    "EventSource",
    "EventType",
    "InputAnsweredEvent",
    "InputAnsweredPayload",
    "InputCancelledEvent",
    "InputCancelledPayload",
    "InputExpiredEvent",
    "InputExpiredPayload",
    "InputRequestedEvent",
    "InputRequestedPayload",
    "LlmCallEvent",
    "LlmCallPayload",
    "LogEvent",
    "LogPayload",
    "MetricEvent",
    "MetricPayload",
    "ProgressEvent",
    "ProgressPayload",
    "RunEvent",
    "RunEventAdapter",
    "StateChangedEvent",
    "StateChangedPayload",
    "ToolCallEvent",
    "ToolCallPayload",
]
