"""SDK exceptions (docs/plan/07 §3.1-3.3).

Every exception an agent may see carries the run error `code` the SDK posts when the agent does
not handle it (07 §3.2 outcome table) and whether that failure is `retryable`.
"""

import asyncio
from typing import Any


class AgentError(Exception):
    """Raise to fail the run with your own error code."""

    code: str = "AGENT_ERROR"
    retryable: bool = False

    def __init__(
        self, code: str | None = None, message: str = "", *, retryable: bool | None = None
    ):
        if code is not None:
            self.code = code
        if retryable is not None:
            self.retryable = retryable
        self.message = message or self.code
        super().__init__(self.message)


class BrokerError(AgentError):
    """An error response from the broker that has no more specific exception."""

    def __init__(
        self, code: str, message: str, *, status: int, details: dict[str, Any] | None = None
    ):
        super().__init__(code, message)
        self.status = status
        self.details = details or {}


class PermissionDenied(AgentError):
    code = "CAPABILITY_DENIED"


class PolicyDenied(AgentError):
    code = "POLICY_DENIED"

    def __init__(self, reason_code: str | None = None, message: str = ""):
        super().__init__(None, message or f"policy denied: {reason_code}")
        self.reason_code = reason_code


class ActionRejected(AgentError):
    code = "ACTION_REJECTED"

    def __init__(self, message: str = "", *, input_request_id: str | None = None):
        super().__init__(None, message or "the buyer rejected this action")
        self.input_request_id = input_request_id


class InputTimeout(AgentError):
    code = "INPUT_TIMEOUT"


class OutcomeUnknown(AgentError):
    """An earlier attempt claimed this action and never completed it (`actions.once`)."""

    code = "OUTCOME_UNKNOWN"

    def __init__(self, key: str):
        super().__init__(
            None, f"the outcome of action '{key}' is unknown (claimed by an earlier attempt)"
        )
        self.key = key


class ToolError(AgentError):
    code = "TOOL_ERROR"

    def __init__(self, tool_code: str, message: str = ""):
        super().__init__(None, message or tool_code)
        self.tool_code = tool_code


class NeedsConnection(AgentError):
    code = "NEEDS_CONNECTION"


class BrokerUnavailable(AgentError):
    code = "BROKER_UNAVAILABLE"
    retryable = True


class StructuredOutputInvalid(AgentError):
    code = "STRUCTURED_OUTPUT_INVALID"

    def __init__(self, raw: str = "", message: str = ""):
        super().__init__(None, message or "the model did not return valid JSON for the schema")
        self.raw = raw


class ModelUnavailable(AgentError):
    code = "MODEL_UNAVAILABLE"
    retryable = True


class ApprovalPending(AgentError):
    """Internal: a policy approval is open (handled inside `ctx.tools.call`)."""

    code = "APPROVAL_PENDING"

    def __init__(self, input_request_id: str):
        super().__init__(None, "approval pending")
        self.input_request_id = input_request_id


class Cancelled(asyncio.CancelledError):
    """The run was cancelled. Subclasses CancelledError so `except Exception` cannot swallow it."""

    code = "RUN_CANCELLED"
    retryable = False


__all__ = [
    "ActionRejected",
    "AgentError",
    "ApprovalPending",
    "BrokerError",
    "BrokerUnavailable",
    "Cancelled",
    "InputTimeout",
    "ModelUnavailable",
    "NeedsConnection",
    "OutcomeUnknown",
    "PermissionDenied",
    "PolicyDenied",
    "StructuredOutputInvalid",
    "ToolError",
]
