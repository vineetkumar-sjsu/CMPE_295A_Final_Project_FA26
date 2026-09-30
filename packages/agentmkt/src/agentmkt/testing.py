"""Test helpers: an in-memory fake broker (httpx.MockTransport) and a virtual clock.

Use them to unit-test an agent without a platform: give `Agent.transport` a
`FakeBroker().transport()` and call `await agent.lifecycle(env)`.
"""

import base64
import json
from collections.abc import Callable
from typing import Any

import httpx

Handler = Callable[[httpx.Request], httpx.Response | tuple[int, Any] | dict[str, Any] | None]


def make_token(slug: str = "echo") -> str:
    def b64(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{b64({'alg': 'HS256'})}.{b64({'agt': slug, 'sub': 'run-1'})}.sig"


def error(status: int, code: str, message: str = "", **details: Any) -> tuple[int, Any]:
    return status, {"error": {"code": code, "message": message or code, "details": details}}


class VirtualClock:
    """`sleep` advances virtual time instantly."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


HANDSHAKE: dict[str, Any] = {
    "run": {
        "id": "11111111-1111-4111-8111-111111111111",
        "attempt": 1,
        "trigger": "manual",
        "installation_id": "22222222-2222-4222-8222-222222222222",
        "agent_slug": "echo",
        "agent_version": "0.1.0",
        "created_at": "2026-12-01T17:03:00Z",
        "parent_run_id": None,
        "input": {"behaviour": "ok"},
    },
    "config": {"message": "hello"},
    "mode": "ready_to_use",
    "capabilities": ["llm:mock", "tool:helpdesk.list_tickets", "input:ask"],
    "limits": {"active_timeout_s": 600, "max_input_wait_s": 86400, "active_seconds_used": 0},
    "heartbeat_interval_s": 0.02,
    "server_time": "2026-12-01T17:03:00Z",
}


class FakeBroker:
    """Routes `/sdk/v1` calls to per-path handlers and records every request."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.handshake: dict[str, Any] = json.loads(json.dumps(HANDSHAKE))
        self.results: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.event_posts = 0
        self.heartbeats = 0
        self.tokens: list[str] = []
        self.handlers: dict[tuple[str, str], Handler] = {}
        self.down = False  # every call fails with a connect error while True

    def on(self, method: str, path: str, handler: Handler) -> None:
        self.handlers[(method, path)] = handler

    def paths(self, method: str | None = None) -> list[str]:
        return [p for m, p, _ in self.calls if method is None or m == method]

    def _default(self, request: httpx.Request, body: Any) -> tuple[int, Any]:
        path = request.url.path
        if path == "/sdk/v1/handshake":
            return 200, self.handshake
        if path == "/sdk/v1/heartbeat":
            self.heartbeats += 1
            return 200, {"cancel_requested": False}
        if path == "/sdk/v1/events":
            self.event_posts += 1
            self.events.extend(body["events"])
            return 200, {"accepted": len(body["events"]), "rejected": []}
        if path == "/sdk/v1/result":
            self.results.append(body)
            return 200, {"recorded": True}
        return error(404, "NOT_FOUND", f"no fake route for {request.method} {path}")

    def transport(self) -> httpx.MockTransport:
        def handle(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content) if request.content else None
            self.calls.append((request.method, request.url.path, body))
            self.tokens.append(request.headers.get("Authorization", ""))
            if self.down:
                raise httpx.ConnectError("broker down", request=request)
            handler = self.handlers.get((request.method, request.url.path))
            out = handler(request) if handler else None
            if out is None:
                out = self._default(request, body)
            if isinstance(out, httpx.Response):
                return out
            if isinstance(out, dict):
                out = (200, out)
            status, payload = out
            return httpx.Response(status, json=payload)

        return httpx.MockTransport(handle)
