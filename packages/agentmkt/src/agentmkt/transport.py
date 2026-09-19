"""`BrokerClient`: the SDK's HTTP transport to the broker (docs/plan/07 §3.3).

- Base URL `PLATFORM_BROKER_URL`; headers `Authorization: Bearer <token>`, `X-Request-Id`,
  `User-Agent: agentmkt-sdk/<version>`.
- Timeouts: connect 5 s; read 30 s by default (callers pass 330 s for chat, `wait + 10` for long
  polls).
- Every `/sdk/v1` call is safe to retry. Retried: connect errors, timeouts, 429 (honouring
  `Retry-After` up to 10 s), 502, 503 (but `MODEL_UNAVAILABLE` at most 2 times), 504.
  Backoff `min(4, 0.5 * 2^n) + uniform(0, 0.25)` s. After 25 s of cumulative failure (the outage
  budget) the call raises `BrokerUnavailable`.
- Error responses are mapped to the SDK exceptions.
"""

import asyncio
import random
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from agentmkt._version import __version__
from agentmkt.errors import (
    ActionRejected,
    AgentError,
    ApprovalPending,
    BrokerError,
    BrokerUnavailable,
    Cancelled,
    InputTimeout,
    ModelUnavailable,
    NeedsConnection,
    PermissionDenied,
    PolicyDenied,
    StructuredOutputInvalid,
    ToolError,
)

OUTAGE_BUDGET_S = 25.0
DEFAULT_READ_TIMEOUT_S = 30.0
CONNECT_TIMEOUT_S = 5.0
MAX_RETRY_AFTER_S = 10.0
MODEL_UNAVAILABLE_RETRIES = 2
RETRY_STATUSES = frozenset({429, 502, 503, 504})
NO_RETRY_CODES = frozenset({"BUDGET_EXCEEDED"})
_TRANSIENT = (httpx.TransportError,)


def _error_from(status: int, body: Any) -> BaseException:
    err = body.get("error", {}) if isinstance(body, dict) else {}
    if not isinstance(err, dict):
        err = {}
    code = str(err.get("code") or f"HTTP_{status}")
    message = str(err.get("message") or code)
    details = err.get("details") if isinstance(err.get("details"), dict) else {}
    assert isinstance(details, dict)
    match code:
        case "CAPABILITY_DENIED":
            return PermissionDenied(None, message)
        case "POLICY_DENIED":
            return PolicyDenied(details.get("reason_code"), message)
        case "ACTION_REJECTED":
            return ActionRejected(message, input_request_id=details.get("input_request_id"))
        case "APPROVAL_EXPIRED":
            return InputTimeout(None, message)
        case "APPROVAL_PENDING":
            return ApprovalPending(str(details.get("input_request_id", "")))
        case "TOOL_ERROR":
            return ToolError(str(details.get("tool_code") or "TOOL_ERROR"), message)
        case "UNKNOWN_TOOL":
            return ToolError("UNKNOWN_TOOL", message)
        case "NEEDS_CONNECTION":
            return NeedsConnection(None, message)
        case "RUN_CANCELLED" | "ATTEMPT_SUPERSEDED":
            return Cancelled(message)
        case "STRUCTURED_OUTPUT_INVALID":
            return StructuredOutputInvalid(str(details.get("raw", "")), message)
        case "MODEL_UNAVAILABLE":
            return ModelUnavailable(None, message)
        case "VALIDATION_ERROR" | "IDEMPOTENCY_KEY_REQUIRED":
            return AgentError(code, message)
        case _:
            return BrokerError(code, message, status=status, details=details)


class BrokerClient:
    """Async client for `/sdk/v1`. The token can be replaced while calls are in flight."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        jitter: Callable[[], float] = lambda: random.uniform(0, 0.25),  # noqa: S311
        outage_budget_s: float = OUTAGE_BUDGET_S,
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._sleep = sleep
        self._clock = clock
        self._jitter = jitter
        self.outage_budget_s = outage_budget_s
        self._http = httpx.AsyncClient(
            base_url=self.base_url,
            transport=transport,
            timeout=httpx.Timeout(DEFAULT_READ_TIMEOUT_S, connect=CONNECT_TIMEOUT_S),
            headers={"User-Agent": f"agentmkt-sdk/{__version__}"},
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    def _backoff(self, n: int) -> float:
        return float(min(4.0, 0.5 * 2**n) + self._jitter())

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout_s: float | None = None,
    ) -> Any:
        """Send one logical call (with retries) and return the decoded JSON body."""
        failing_since: float | None = None
        attempt = 0
        model_unavailable = 0
        timeout = httpx.Timeout(timeout_s or DEFAULT_READ_TIMEOUT_S, connect=CONNECT_TIMEOUT_S)
        while True:
            hdrs = {
                "Authorization": f"Bearer {self.token}",
                "X-Request-Id": str(uuid.uuid4()),
                **(headers or {}),
            }
            delay: float | None = None
            last: BaseException
            try:
                resp = await self._http.request(
                    method, path, json=json, params=params, headers=hdrs, timeout=timeout
                )
            except _TRANSIENT as exc:
                last = BrokerUnavailable(None, f"broker unreachable: {type(exc).__name__}")
            else:
                if resp.status_code < 400:
                    return resp.json() if resp.content else {}
                try:
                    body = resp.json()
                except ValueError:
                    body = {}
                error = _error_from(resp.status_code, body)
                code = getattr(error, "code", "")
                if resp.status_code not in RETRY_STATUSES or code in NO_RETRY_CODES:
                    raise error
                if isinstance(error, ModelUnavailable):
                    model_unavailable += 1
                    if model_unavailable > MODEL_UNAVAILABLE_RETRIES:
                        raise error
                if resp.status_code == 429:
                    retry_after = resp.headers.get("Retry-After")
                    try:
                        delay = min(MAX_RETRY_AFTER_S, max(0.0, float(retry_after or "")))
                    except ValueError:
                        delay = None
                last = error
            now = self._clock()
            if failing_since is None:
                failing_since = now
            if now - failing_since >= self.outage_budget_s:
                if isinstance(last, ModelUnavailable):
                    raise last
                raise BrokerUnavailable(
                    None, f"broker unavailable for {self.outage_budget_s:.0f} s: {last}"
                )
            await self._sleep(delay if delay is not None else self._backoff(attempt))
            attempt += 1


__all__ = ["OUTAGE_BUDGET_S", "BrokerClient"]
