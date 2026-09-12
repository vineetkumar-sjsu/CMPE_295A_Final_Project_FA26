"""Shared models and enums used by every service (owner: VK, docs/plan/02 §3, §5)."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class RequestModel(BaseModel):
    """Base for request bodies: unknown fields are rejected."""

    model_config = ConfigDict(extra="forbid")


class ResponseModel(BaseModel):
    """Base for response bodies: unknown fields are ignored (forward compatibility)."""

    model_config = ConfigDict(extra="ignore")


class RunState(StrEnum):
    queued = "queued"
    preparing = "preparing"
    running = "running"
    waiting_input = "waiting_input"
    cancelling = "cancelling"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"


TERMINAL_RUN_STATES = frozenset({RunState.succeeded, RunState.failed, RunState.cancelled})


class AttemptState(StrEnum):
    preparing = "preparing"
    running = "running"
    finished = "finished"


class AttemptOutcome(StrEnum):
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"
    lost = "lost"
    crashed = "crashed"
    oom = "oom"
    timeout = "timeout"


class InputRequestState(StrEnum):
    open = "open"
    answered = "answered"
    expired = "expired"
    cancelled = "cancelled"


class InputRequestKind(StrEnum):
    agent = "agent"
    policy = "policy"


class Trigger(StrEnum):
    manual = "manual"
    schedule = "schedule"
    webhook = "webhook"
    agent = "agent"
    certification = "certification"


class DeliveryMode(StrEnum):
    ready_to_use = "ready_to_use"
    configurable = "configurable"


class Role(StrEnum):
    buyer = "buyer"
    developer = "developer"
    admin = "admin"


class ErrorBody(ResponseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    request_id: str = ""


class ErrorEnvelope(ResponseModel):
    error: ErrorBody


class Page[T](ResponseModel):
    items: list[T]
    next_cursor: str | None = None


class HealthResponse(ResponseModel):
    status: str
