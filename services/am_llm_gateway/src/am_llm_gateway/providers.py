"""Provider adapters (docs/plan/06 §2.4).

A provider turns `(model, system, messages)` into text plus token usage. The mock provider is
handled by the service with `am_llm_rules` (it needs the response schema and the run's rules).
Providers are injected into the app so tests use fakes.
"""

import asyncio
import importlib
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import anthropic
import httpx
import structlog

log = structlog.get_logger()

ANTHROPIC_TIMEOUT_S = 120.0
OPENAI_TIMEOUT_S = 120.0
OLLAMA_TIMEOUT_S = 120.0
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
        json_mode: bool = False,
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
        json_mode: bool = False,
    ) -> ProviderResult:
        # `json_mode` is not needed: the schema instruction is in the system prompt (06 §2.3).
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


def _with_system(system: str | None, messages: Sequence[dict[str, str]]) -> list[dict[str, str]]:
    return ([{"role": "system", "content": system}] if system else []) + [
        {"role": m["role"], "content": m["content"]} for m in messages
    ]


async def _retrying[T](
    name: str,
    call: Callable[[], Awaitable[T]],
    retryable: Callable[[Exception], bool],
    is_provider_error: Callable[[Exception], bool],
    sleep: Sleep,
) -> T:
    """Two retries (1 s, 4 s) on retryable errors, then ProviderUnavailable (06 §2.4)."""
    attempt = 0
    while True:
        try:
            return await call()
        except Exception as exc:
            if not is_provider_error(exc):
                raise
            if retryable(exc) and attempt < len(RETRY_DELAYS_S):
                log.warning(f"{name}.retry", attempt=attempt + 1, error=type(exc).__name__)
                await sleep(RETRY_DELAYS_S[attempt])
                attempt += 1
                continue
            if retryable(exc):
                raise ProviderUnavailable(f"{name}: {type(exc).__name__}") from exc
            raise ProviderRejected(f"{name} rejected the request: {exc}") from exc


class OpenAIProvider:
    """OpenAI chat completions (optional extra `openai`), same semantics as Anthropic.

    The `openai` package is imported lazily; `client` may be any object with an async
    `chat.completions.create(**kwargs)` (tests pass a fake).
    """

    def __init__(self, api_key: str, *, client: Any | None = None, sleep: Sleep = asyncio.sleep):
        if client is None:
            try:
                openai = importlib.import_module("openai")
            except ImportError as exc:
                raise ProviderUnavailable(
                    "openai: install the llm-gateway extra 'openai' to use this provider"
                ) from exc
            client = openai.AsyncOpenAI(api_key=api_key, timeout=OPENAI_TIMEOUT_S, max_retries=0)
        self._client = client
        self._sleep = sleep

    @staticmethod
    def _is_api_error(exc: Exception) -> bool:
        return any(c.__name__ == "APIError" for c in type(exc).__mro__)

    @staticmethod
    def _retryable(exc: Exception) -> bool:
        names = {c.__name__ for c in type(exc).__mro__}
        if "APIConnectionError" in names or "APITimeoutError" in names:
            return True
        status = getattr(exc, "status_code", None)
        return isinstance(status, int) and (status == 429 or status >= 500)

    async def complete(
        self,
        *,
        model: str,
        system: str | None,
        messages: Sequence[dict[str, str]],
        max_tokens: int,
        temperature: float,
        json_mode: bool = False,
    ) -> ProviderResult:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": _with_system(system, messages),
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        resp = await _retrying(
            "openai",
            lambda: self._client.chat.completions.create(**kwargs),
            self._retryable,
            self._is_api_error,
            self._sleep,
        )
        choices = getattr(resp, "choices", None) or []
        message = getattr(choices[0], "message", None) if choices else None
        usage = getattr(resp, "usage", None)
        return ProviderResult(
            content=str(getattr(message, "content", "") or ""),
            input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
        )


class _OllamaStatusError(Exception):
    def __init__(self, status: int, text: str):
        super().__init__(f"HTTP {status}: {text[:200]}")
        self.status_code = status


class OllamaProvider:
    """Ollama `POST {AM_OLLAMA_URL}/api/chat` (non-streaming); `format: "json"` with a schema."""

    def __init__(
        self,
        base_url: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Sleep = asyncio.sleep,
    ):
        self._base_url = base_url.rstrip("/")
        self._transport = transport
        self._sleep = sleep

    @staticmethod
    def _is_provider_error(exc: Exception) -> bool:
        return isinstance(exc, httpx.TransportError | _OllamaStatusError)

    @staticmethod
    def _retryable(exc: Exception) -> bool:
        if isinstance(exc, httpx.TransportError):
            return True
        status = getattr(exc, "status_code", 0)
        return status == 429 or status >= 500

    async def complete(
        self,
        *,
        model: str,
        system: str | None,
        messages: Sequence[dict[str, str]],
        max_tokens: int,
        temperature: float,
        json_mode: bool = False,
    ) -> ProviderResult:
        body: dict[str, Any] = {
            "model": model,
            "messages": _with_system(system, messages),
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        if json_mode:
            body["format"] = "json"

        async def call() -> dict[str, Any]:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=OLLAMA_TIMEOUT_S
            ) as client:
                resp = await client.post(f"{self._base_url}/api/chat", json=body)
            if resp.status_code >= 400:
                raise _OllamaStatusError(resp.status_code, resp.text)
            data: dict[str, Any] = resp.json()
            return data

        data = await _retrying(
            "ollama", call, self._retryable, self._is_provider_error, self._sleep
        )
        return ProviderResult(
            content=str((data.get("message") or {}).get("content", "")),
            input_tokens=int(data.get("prompt_eval_count", 0) or 0),
            output_tokens=int(data.get("eval_count", 0) or 0),
        )
