"""agentmkt: the SDK for writing AgentMkt agents (docs/plan/07 §3)."""

from agentmkt._version import PROTOCOL, __version__
from agentmkt.agent import Agent, RunContext
from agentmkt.errors import (
    ActionRejected,
    AgentError,
    BrokerUnavailable,
    Cancelled,
    InputTimeout,
    ModelUnavailable,
    NeedsConnection,
    OutcomeUnknown,
    PermissionDenied,
    PolicyDenied,
    StructuredOutputInvalid,
    ToolError,
)
from agentmkt.models import ChatResult, Passage, Preview, RunInfo

__all__ = [
    "PROTOCOL",
    "ActionRejected",
    "Agent",
    "AgentError",
    "BrokerUnavailable",
    "Cancelled",
    "ChatResult",
    "InputTimeout",
    "ModelUnavailable",
    "NeedsConnection",
    "OutcomeUnknown",
    "Passage",
    "PermissionDenied",
    "PolicyDenied",
    "Preview",
    "RunContext",
    "RunInfo",
    "StructuredOutputInvalid",
    "ToolError",
    "__version__",
]
