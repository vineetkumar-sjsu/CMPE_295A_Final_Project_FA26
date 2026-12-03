"""Provider adapters (docs/plan/06 §2.4).

A provider turns `(model, system, messages)` into text plus token usage. The mock provider is
handled by the service with `am_llm_rules` (it needs the response schema and the run's rules).
Providers are injected into the app so tests use fakes.
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import anthropic
import structlog

log = structlog.get_logger()

ANTHROPIC_TIMEOUT_S = 120.0
RETRY_DELAYS_S = (1.0, 4.0)  # two retries on 429 / 5xx / overloaded


class ProviderUnavailable(Exception):
    """The provider failed or timed out after retries → 503 MODEL_UNAVAILABLE."""


class ProviderRejected(Exception):
    """The provider rejected the request (non-retryable 4xx) → 502 UPSTREAM_ERROR."""


@dataclass(frozen=True)
class ProviderResult:
    content: str
    input_tokens: int
    output_tokens: int


class Provider(Protocol):
    async def complete(
        self,
        *,
        model: str,
        system: str | None,
        messages: Sequence[dict[str, str]],
        max_tokens: int,
        temperature: float,
    ) -> ProviderResult: ...


Sleep = Callable[[float], Awaitable[None]]


class AnthropicProvider:
    """`AsyncAnthropic().messages.create` with our own retry policy (SDK retries disabled)."""

    def __init__(
        self,
        api_key: str,
        *,
        client: Any | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._client = client or anthropic.AsyncAnthropic(
            api_key=api_key, timeout=ANTHROPIC_TIMEOUT_S, max_retries=0
        )
        self._sleep = sleep

    @staticmethod
    def _retryable(exc: Exception) -> bool:
        if isinstance(exc, anthropic.APIConnectionError):  # includes APITimeoutError
            return True
        if isinstance(exc, anthropic.APIStatusError):
            return exc.status_code == 429 or exc.status_code >= 500
        return False

    async def complete(
        self,
        *,
        model: str,
        system: str | None,
        messages: Sequence[dict[str, str]],
        max_tokens: int,
        temperature: float,
    ) -> ProviderResult:
        # anthropic 2.x `messages.create` has no `temperature` parameter; it is not sent.
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": list(messages),
            "max_tokens": max_tokens,
        }
        if system:
            kwargs["system"] = system
        attempt = 0
        while True:
            try:
                resp = await self._client.messages.create(**kwargs)
            except Exception as exc:
                if not isinstance(exc, anthropic.APIError):
                    raise
                if self._retryable(exc) and attempt < len(RETRY_DELAYS_S):
                    log.warning("anthropic.retry", attempt=attempt + 1, error=type(exc).__name__)
                    await self._sleep(RETRY_DELAYS_S[attempt])
                    attempt += 1
                    continue
                if self._retryable(exc):
                    raise ProviderUnavailable(f"anthropic: {type(exc).__name__}") from exc
                raise ProviderRejected(f"anthropic rejected the request: {exc}") from exc
            text = "".join(
                getattr(block, "text", "")
                for block in getattr(resp, "content", []) or []
                if getattr(block, "type", None) == "text"
            )
            usage = getattr(resp, "usage", None)
            return ProviderResult(
                content=text,
                input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
                output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
            )
