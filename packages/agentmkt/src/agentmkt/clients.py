"""Run-context clients: llm, tools, human, events, actions, knowledge, agents, mcp (07 §3.1)."""

import asyncio
import json
import math
import re
import uuid
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel

from agentmkt.errors import (
    AgentError,
    ApprovalPending,
    Cancelled,
    InputTimeout,
    OutcomeUnknown,
    PermissionDenied,
)
from agentmkt.models import ChatResult, Passage, Preview, choices_schema
from agentmkt.redact import redact_text, redact_value
from agentmkt.transport import BrokerClient
from agentmkt.untrusted import evidence

KEY_PATTERN = re.compile(r"^[A-Za-z0-9_.:\-]{1,128}$")
LONG_POLL_S = 25
CHAT_TIMEOUT_S = 330.0


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(v) for v in value]
    return value


def _check_key(key: str) -> None:
    if not KEY_PATTERN.match(key):
        raise ValueError(f"key must match {KEY_PATTERN.pattern}")


# --- LLM ---------------------------------------------------------------------


class LLMClient:
    def __init__(self, broker: BrokerClient):
        self._broker = broker

    async def chat[T: BaseModel](
        self,
        profile: str,
        messages: Sequence[dict[str, str]],
        *,
        response_model: type[T] | None = None,
        max_tokens: int = 1024,
        temperature: float = 0.2,
    ) -> ChatResult[T]:
        """Chat with an LLM profile. With `response_model` the reply is parsed and validated."""
        body: dict[str, Any] = {
            "profile": profile,
            "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if response_model is not None:
            body["response_schema"] = response_model.model_json_schema()
        data = await self._broker.request(
            "POST", "/sdk/v1/llm/chat", json=body, timeout_s=CHAT_TIMEOUT_S
        )
        parsed: T | None = None
        if response_model is not None and data.get("parsed") is not None:
            parsed = response_model.model_validate(data["parsed"])
        usage = data.get("usage") or {}
        return ChatResult[T](
            content=data.get("content", ""),
            parsed=parsed,
            model=data.get("model", ""),
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            cost_micros=int(data.get("cost_micros", 0)),
        )


# --- Human questions -----------------------------------------------------------


class HumanClient:
    def __init__(self, broker: BrokerClient):
        self._broker = broker

    async def wait(self, request_id: str) -> dict[str, Any]:
        """Long-poll an input request until it is no longer open; returns the final request."""
        while True:
            data: dict[str, Any] = await self._broker.request(
                "GET",
                f"/sdk/v1/human/requests/{request_id}",
                params={"wait": LONG_POLL_S},
                timeout_s=LONG_POLL_S + 10,
            )
            if data.get("state") != "open":
                return data

    async def ask(
        self,
        key: str,
        *,
        title: str,
        prompt: str,
        choices: list[str] | None = None,
        schema: dict[str, Any] | None = None,
        preview: Preview | None = None,
        consequence: str | None = None,
        timeout_s: int = 86400,
    ) -> dict[str, Any]:
        """Ask the buyer a question and wait for the answer.

        Derive `key` from what is being approved (never from time or randomness) so a retried
        attempt reuses the existing answer.
        """
        _check_key(key)
        if key.startswith("policy:"):
            raise ValueError("keys starting with 'policy:' are reserved for the platform")
        if (choices is None) == (schema is None):
            raise ValueError("pass exactly one of choices or schema")
        if choices is not None and not choices:
            raise ValueError("choices must not be empty")
        if timeout_s < 1:
            raise ValueError("timeout_s must be at least 1")
        body: dict[str, Any] = {
            "key": key,
            "title": title,
            "prompt": prompt,
            "schema": choices_schema(choices) if choices is not None else schema,
            "preview": preview.model_dump(mode="json") if preview is not None else None,
            "consequence": consequence,
            "timeout_s": timeout_s,
        }
        data: dict[str, Any] = await self._broker.request(
            "POST", "/sdk/v1/human/requests", json=body
        )
        if data.get("state") == "open":
            data = await self.wait(str(data["id"]))
        state = data.get("state")
        if state == "answered":
            answer: dict[str, Any] = data.get("answer") or {}
            return answer
        if state == "expired":
            raise InputTimeout(None, f"question '{key}' expired without an answer")
        raise Cancelled(f"question '{key}' was cancelled")


# --- Tools ---------------------------------------------------------------------


class ToolsClient:
    def __init__(self, broker: BrokerClient, human: HumanClient):
        self._broker = broker
        self._human = human

    async def call(
        self, tool: str, args: dict[str, Any], *, idempotency_key: str | None = None
    ) -> dict[str, Any]:
        """Call a marketplace tool. Policy approvals are waited for transparently."""
        if idempotency_key is not None:
            _check_key(idempotency_key)
        body = {"args": _jsonable(args), "idempotency_key": idempotency_key}
        path = f"/sdk/v1/tools/{tool}"
        try:
            data = await self._broker.request("POST", path, json=body)
        except ApprovalPending as pending:
            await self._human.wait(pending.input_request_id)
            try:
                data = await self._broker.request("POST", path, json=body)
            except ApprovalPending as again:
                raise AgentError(
                    "APPROVAL_LOOP", f"tool '{tool}' still needs approval after one was answered"
                ) from again
        result: dict[str, Any] = data.get("result") or {}
        return result

    async def list(self) -> list[dict[str, Any]]:
        data = await self._broker.request("GET", "/sdk/v1/tools")
        items: list[dict[str, Any]] = data.get("items", [])
        return items


# --- Events --------------------------------------------------------------------

EVENT_BUFFER_MAX = 1000
FLUSH_EVERY_N = 50
FLUSH_EVERY_S = 1.0
EVENTS_PER_REQUEST = 200
MediaType = Literal["text/plain", "text/markdown", "application/json", "text/csv"]


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class EventsClient:
    """Buffered run events: flushed every 1 s or 50 events, on result and on exit."""

    def __init__(self, broker: BrokerClient):
        self._broker = broker
        self._buffer: deque[dict[str, Any]] = deque()
        self._dropped = False
        self._wake = asyncio.Event()
        self._lock = asyncio.Lock()

    @property
    def pending(self) -> int:
        return len(self._buffer)

    def _add(self, type_: str, payload: dict[str, Any]) -> None:
        if len(self._buffer) >= EVENT_BUFFER_MAX:
            self._buffer.popleft()
            if not self._dropped:
                self._dropped = True
                self._buffer.popleft()
                self._buffer.append(
                    self._event(
                        "log",
                        {
                            "level": "warning",
                            "message": "event buffer full; dropping the oldest events",
                            "fields": {},
                        },
                    )
                )
        self._buffer.append(self._event(type_, payload))
        if len(self._buffer) >= FLUSH_EVERY_N:
            self._wake.set()

    @staticmethod
    def _event(type_: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "client_event_id": uuid.uuid4().hex,
            "type": type_,
            "occurred_at": _now(),
            "payload": payload,
        }

    def log(
        self, level: Literal["debug", "info", "warning", "error"], message: str, **fields: Any
    ) -> None:
        if level not in ("debug", "info", "warning", "error"):
            raise ValueError("level must be debug, info, warning or error")
        safe_fields = redact_value(_jsonable(fields))
        try:
            json.dumps(safe_fields)
        except (TypeError, ValueError):
            safe_fields = {k: repr(v) for k, v in safe_fields.items()}
        self._add(
            "log",
            {"level": level, "message": redact_text(str(message))[:4000], "fields": safe_fields},
        )

    def progress(self, percent: int | None, message: str) -> None:
        if percent is not None and not 0 <= percent <= 100:
            raise ValueError("percent must be between 0 and 100")
        self._add("progress", {"percent": percent, "message": redact_text(str(message))[:500]})

    def metric(self, name: str, value: float, unit: str | None = None) -> None:
        if not 1 <= len(name) <= 120:
            raise ValueError("metric name must be 1-120 characters")
        if not math.isfinite(value):
            raise ValueError("metric value must be finite")
        if unit is not None and len(unit) > 32:
            raise ValueError("unit must be at most 32 characters")
        self._add("metric", {"name": name, "value": value, "unit": unit})

    def artifact(self, name: str, media_type: MediaType, content: str) -> None:
        if media_type not in ("text/plain", "text/markdown", "application/json", "text/csv"):
            raise ValueError("unsupported media_type")
        if len(content) > 65536:
            raise ValueError("artifact content is limited to 65,536 characters")
        self._add(
            "artifact",
            {
                "name": redact_text(name)[:200] or "artifact",
                "media_type": media_type,
                "content": content,
            },
        )

    async def flush(self) -> None:
        """Send every buffered event. Events stay buffered if the broker is unreachable."""
        async with self._lock:
            while self._buffer:
                batch = [self._buffer[i] for i in range(min(EVENTS_PER_REQUEST, len(self._buffer)))]
                await self._broker.request("POST", "/sdk/v1/events", json={"events": batch})
                for _ in batch:
                    self._buffer.popleft()
            self._dropped = False
            self._wake.clear()

    async def run_flusher(self) -> None:
        """Background loop used by the lifecycle: flush every second or when 50 are buffered."""
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=FLUSH_EVERY_S)
            except TimeoutError:
                pass
            self._wake.clear()
            if self._buffer:
                try:
                    await self.flush()
                except AgentError:
                    pass  # kept buffered; retried on the next tick and at exit


# --- Actions -------------------------------------------------------------------


class ActionsClient:
    def __init__(self, broker: BrokerClient, claim_token: str):
        self._broker = broker
        self._claim_token = claim_token

    async def once[T](
        self, key: str, fn: Callable[[], Awaitable[T]], *, resume_in_doubt: bool = False
    ) -> T:
        """Run `fn` at most once per run for `key`, across attempts.

        - completed earlier: returns the stored result (fn is not called);
        - claimed by an earlier attempt that never completed (in doubt): raises `OutcomeUnknown`,
          unless `resume_in_doubt=True`, in which case fn runs and the result is forced in;
        - otherwise: runs fn and stores its JSON-serialisable result.
        """
        _check_key(key)
        headers = {"X-Claim-Token": self._claim_token}
        claim = await self._broker.request(
            "POST", "/sdk/v1/actions/claim", json={"key": key}, headers=headers
        )
        status = claim.get("status")
        if status == "completed":
            stored: T = claim.get("result")
            return stored
        force = False
        if status == "in_doubt":
            if not resume_in_doubt:
                raise OutcomeUnknown(key)
            force = True
        result = await fn()
        await self._broker.request(
            "POST",
            "/sdk/v1/actions/complete",
            json={"key": key, "result": _jsonable(result), "force": force},
            headers=headers,
        )
        return result


# --- Knowledge (P2) and agents (P3) ----------------------------------------------


class KnowledgeClient:
    def __init__(self, broker: BrokerClient, capabilities: frozenset[str]):
        self._broker = broker
        self._caps = capabilities

    async def search(self, query: str, top_k: int = 5) -> list[Passage]:
        if "knowledge:search" not in self._caps:
            raise PermissionDenied(None, "this agent has no knowledge:search permission")
        data = await self._broker.request(
            "POST", "/sdk/v1/knowledge/search", json={"query": query, "top_k": top_k}
        )
        return [Passage.model_validate(p) for p in data.get("passages", [])]

    def as_evidence(self, passages: Sequence[Passage], boundary: str) -> str:
        return "\n".join(
            evidence(p.text, ref=p.ref, source="knowledge", boundary=boundary) for p in passages
        )


TERMINAL_RUN_STATES = frozenset({"succeeded", "failed", "cancelled"})


class AgentsClient:
    def __init__(self, broker: BrokerClient):
        self._broker = broker

    async def start(self, agent_slug: str, *, key: str, input: dict[str, Any] | None = None) -> str:
        _check_key(key)
        data = await self._broker.request(
            "POST",
            "/sdk/v1/agents/start",
            json={"agent_slug": agent_slug, "key": key, "input": _jsonable(input)},
        )
        return str(data["run_id"])

    async def wait(self, run_id: str, timeout_s: int = 600) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        while True:
            wait = max(0, min(LONG_POLL_S, int(deadline - loop.time())))
            data: dict[str, Any] = await self._broker.request(
                "GET",
                f"/sdk/v1/agents/runs/{run_id}",
                params={"wait": wait},
                timeout_s=wait + 10,
            )
            if data.get("state") in TERMINAL_RUN_STATES or loop.time() >= deadline:
                return data


class McpEndpoint:
    """The broker's MCP facade for this run (P3). `headers()` always carries the current token."""

    def __init__(self, broker: BrokerClient):
        self._broker = broker

    @property
    def url(self) -> str:
        return f"{self._broker.base_url}/mcp"

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._broker.token}"}


__all__ = [
    "ActionsClient",
    "AgentsClient",
    "EventsClient",
    "HumanClient",
    "KnowledgeClient",
    "LLMClient",
    "McpEndpoint",
    "ToolsClient",
]
