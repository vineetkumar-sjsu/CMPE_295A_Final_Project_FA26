"""`FakeBroker`: the agent-facing broker API (`/sdk/v1`, docs/plan/05 §3) in-process.

It serves one run: a FastAPI app on uvicorn in a background thread. Tools go to an in-memory
sandbox workspace, policy is evaluated with the shared `am_policy` package, approvals follow the
protocol of 05 §4, the LLM is the `am_llm_rules` mock (or a running llm-gateway), and human
questions are answered from the scenario. Everything is recorded for assertions.
"""

import asyncio
import fnmatch
import hashlib
import json
import math
import os
import re
import socket
import threading
import time
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx
import uvicorn
from am_contracts.events import AGENT_EVENT_TYPES, EVENT_PAYLOAD_MODELS
from am_contracts.llm import LlmRule
from am_contracts.scenario import HumanAnswerRule
from am_llm_rules import LlmRuleEngine, mock_usage
from am_policy import PolicyStats
from am_policy import evaluate as evaluate_policy
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import ValidationError

from agentmkt_testkit.catalog import ToolDescriptor, load_catalog

KEY_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,128}$")
PROFILES = ("fast", "smart", "local", "mock")
_SECRET_ARG = re.compile(r"(?i)(token|secret|password|api_?key|card|email)")
_EMAIL = re.compile(r"^([^@]?)[^@]*@(.+)$")
DEFAULT_INTERNAL_TOKEN = "dev-internal-token-change-me-0123456789"  # noqa: S105 (dev default)
#: connectors whose configurable-mode back end is the buyer's live account (05 §6.1)
LIVE_BACKEND_CONNECTORS = frozenset({"stripe"})


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def redact_args(args: Mapping[str, Any]) -> dict[str, Any]:
    """05 §3.3: mask values of secret-looking keys (`***`; emails as `a***@domain`)."""
    out: dict[str, Any] = {}
    for k, v in args.items():
        if _SECRET_ARG.search(k):
            m = _EMAIL.match(v) if isinstance(v, str) else None
            out[k] = f"{m.group(1)}***@{m.group(2)}" if m else "***"
        else:
            out[k] = v
    return out


def _usd(cents: Any) -> str:
    try:
        return f"${int(cents) / 100:,.2f}"
    except (TypeError, ValueError):
        return str(cents)


def render_title(
    template: str | None, tool: str, args: Mapping[str, Any], facts: Mapping[str, Any]
) -> str:
    if not template:
        return f"Approve {tool}"

    def sub(m: re.Match[str]) -> str:
        scope, name = m.group(1), m.group(2)
        if scope == "args":
            return str(args.get(name, ""))
        if name.endswith("_usd"):
            return _usd(facts.get(name[: -len("_usd")]))
        return str(facts.get(name, ""))

    return re.sub(r"\{(args|facts)\.([A-Za-z0-9_]+)\}", sub, template)[:120]


class _ApiError(Exception):
    def __init__(self, status: int, code: str, message: str = "", **details: Any):
        super().__init__(message or code)
        self.status, self.code, self.message, self.details = status, code, message or code, details


@dataclass
class RunSetup:
    """What the platform would know about this run."""

    agent_slug: str
    capabilities: Iterable[str]
    config: dict[str, Any] = field(default_factory=dict)
    input: Any = None
    mode: str = "ready_to_use"
    trigger: str = "manual"
    agent_version: str = "0.1.0"
    agent_name: str = "Agent"
    active_timeout_s: int = 600
    max_input_wait_s: int = 86400
    policy: dict[str, Any] | None = None
    human_answers: Sequence[HumanAnswerRule] = ()
    unanswered: Literal["expire", "fail"] = "expire"
    unanswered_expire_s: float = 1.0
    llm: Literal["mock", "live"] = "mock"
    llm_rules: Sequence[LlmRule | dict[str, Any]] = ()
    gateway_url: str | None = None
    documents: Sequence[dict[str, str]] = ()
    token: str | None = None  # None: any non-empty bearer token is accepted
    heartbeat_interval_s: int = 10
    #: connectors with a live back end the buyer has connected (configurable mode only).
    #: None means every connector is connected (the default for `agentmkt test`).
    connections: frozenset[str] | None = None


@dataclass
class ToolCallRecord:
    id: str
    tool: str
    args: dict[str, Any]
    idempotency_key: str | None
    side_effect: bool
    decision: str
    status: str
    error_code: str | None = None
    amount_cents: int | None = None
    attempt: int = 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "tool_call_id": self.id,
            "tool": self.tool,
            "args": self.args,
            "args_redacted": redact_args(self.args),
            "idempotency_key": self.idempotency_key,
            "side_effect": self.side_effect,
            "decision": self.decision,
            "status": self.status,
            "error_code": self.error_code,
            "attempt": self.attempt,
        }


class FakeBroker:
    """One run's broker. Use as a context manager: `with FakeBroker(setup, ws) as fb: fb.url`."""

    def __init__(
        self,
        setup: RunSetup,
        workspace: Any,
        *,
        catalog: Mapping[str, ToolDescriptor] | None = None,
        tax: Any = None,
    ):
        self.setup = setup
        self.workspace = workspace
        self.tax = tax
        self.catalog = dict(catalog) if catalog is not None else load_catalog()
        self.capabilities = frozenset(setup.capabilities)
        self.run_id = str(uuid.uuid4())
        self.installation_id = str(uuid.uuid4())
        self.created_at = datetime.now(UTC)
        self.attempt = 1
        self.state = "preparing"
        self.cancel_requested = False
        self.results: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.tool_calls: list[ToolCallRecord] = []
        self.llm_calls: list[dict[str, Any]] = []
        self.input_requests: dict[str, dict[str, Any]] = {}
        self.actions: dict[str, dict[str, Any]] = {}
        self.unanswered_keys: list[str] = []
        self.refresh_token: str | None = None
        self._event_ids: set[str] = set()
        self._llm = LlmRuleEngine(list(setup.llm_rules))
        self._lock = threading.RLock()
        self.app = self._build_app()
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self.url = ""

    # --- lifecycle of the fake -------------------------------------------------

    def start(self) -> str:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        config = uvicorn.Config(self.app, log_level="warning", lifespan="off", access_log=False)
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(
            target=self._server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            if time.monotonic() > deadline:  # pragma: no cover
                raise RuntimeError("FakeBroker did not start")
            time.sleep(0.01)
        self.url = f"http://127.0.0.1:{port}"
        return self.url

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=10)

    def __enter__(self) -> "FakeBroker":
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def new_attempt(self) -> int:
        """Start the next attempt (the runner's crash/retry emulation)."""
        with self._lock:
            self.attempt += 1
            self.state = "preparing"
            for action in self.actions.values():
                action.setdefault("history", [])
            return self.attempt

    def cancel(self) -> None:
        with self._lock:
            self.cancel_requested = True
            if self.state not in ("succeeded", "failed", "cancelled"):
                self.state = "cancelling"

    # --- views for the runner ----------------------------------------------------

    def tool_call_dicts(self) -> list[dict[str, Any]]:
        return [c.as_dict() for c in self.tool_calls]

    def input_request_dicts(self) -> list[dict[str, Any]]:
        out = []
        for r in self.input_requests.values():
            self._expire(r)
            out.append({"id": r["id"], "key": r["key"], "kind": r["kind"], "state": r["state"]})
        return out

    def last_result(self) -> dict[str, Any] | None:
        return self.results[-1] if self.results else None

    # --- helpers --------------------------------------------------------------------

    def _auth(self, request: Request) -> None:
        header = request.headers.get("authorization", "")
        token = header[7:] if header.startswith("Bearer ") else ""
        if not token or (self.setup.token is not None and token != self.setup.token):
            raise _ApiError(401, "UNAUTHENTICATED", "missing or invalid run token")

    def _gate(self, *, allow_cancelling: bool = False) -> None:
        if self.state in ("succeeded", "failed", "cancelled"):
            raise _ApiError(409, "RUN_CANCELLED", "the run has ended")
        if self.state == "cancelling" and not allow_cancelling:
            raise _ApiError(409, "RUN_CANCELLED", "the run is being cancelled")

    def _need(self, cap: str) -> None:
        if cap not in self.capabilities:
            raise _ApiError(403, "CAPABILITY_DENIED", f"capability {cap} is not granted")

    @staticmethod
    async def _body(request: Request) -> dict[str, Any]:
        try:
            data = await request.json()
        except ValueError as exc:
            raise _ApiError(422, "VALIDATION_ERROR", "body is not JSON") from exc
        if not isinstance(data, dict):
            raise _ApiError(422, "VALIDATION_ERROR", "body must be an object")
        return data

    def _expire(self, req: dict[str, Any]) -> None:
        if req["state"] == "open" and datetime.now(UTC) >= req["deadline_at"]:
            req["state"] = "expired"

    @staticmethod
    def _public_request(req: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": req["id"],
            "state": req["state"],
            "answer": req["answer"],
            "deadline_at": req["deadline_at"].isoformat().replace("+00:00", "Z"),
        }

    def _answer_for(self, req: dict[str, Any]) -> dict[str, Any] | None:
        for rule in self.setup.human_answers:
            if rule.key_pattern is not None and not fnmatch.fnmatchcase(
                req["key"], rule.key_pattern
            ):
                continue
            if rule.kind is not None and rule.kind != req["kind"]:
                continue
            if rule.tool is not None and rule.tool != req.get("tool"):
                continue
            return dict(rule.answer)
        return None

    def _open_request(
        self,
        *,
        key: str,
        kind: str,
        title: str,
        prompt: str,
        schema: dict[str, Any],
        preview: Any,
        consequence: str | None,
        timeout_s: int,
        tool: str | None = None,
    ) -> dict[str, Any]:
        existing = self.input_requests.get(key)
        if existing is not None and existing["state"] != "cancelled":
            self._expire(existing)
            return existing
        now = datetime.now(UTC)
        req: dict[str, Any] = {
            "id": existing["id"] if existing else str(uuid.uuid4()),
            "key": key,
            "kind": kind,
            "title": title,
            "prompt": prompt,
            "schema": schema,
            "preview": preview,
            "consequence": consequence,
            "tool": tool,
            "attempt": self.attempt,
            "state": "open",
            "answer": None,
            "deadline_at": now + timedelta(seconds=min(timeout_s, self.setup.max_input_wait_s)),
        }
        answer = self._answer_for(req)
        if answer is not None:
            req["state"], req["answer"] = "answered", answer
        else:
            self.unanswered_keys.append(key)
            req["deadline_at"] = now + timedelta(seconds=self.setup.unanswered_expire_s)
        self.input_requests[key] = req
        return req

    def _request_by_id(self, request_id: str) -> dict[str, Any]:
        for req in self.input_requests.values():
            if req["id"] == request_id:
                return req
        raise _ApiError(404, "NOT_FOUND", "input request not found")

    # --- the app --------------------------------------------------------------------------

    def _build_app(self) -> FastAPI:
        app = FastAPI(title="agentmkt-testkit FakeBroker")

        @app.exception_handler(_ApiError)
        async def _err(request: Request, exc: _ApiError) -> JSONResponse:
            return JSONResponse(
                status_code=exc.status,
                content={
                    "error": {
                        "code": exc.code,
                        "message": exc.message,
                        "details": exc.details,
                        "request_id": request.headers.get("x-request-id", str(uuid.uuid4())),
                    }
                },
            )

        @app.get("/healthz")
        async def healthz() -> dict[str, str]:
            return {"status": "ok"}

        # -- lifecycle (05 §3.1) --

        @app.post("/sdk/v1/handshake")
        async def handshake(request: Request) -> dict[str, Any]:
            self._auth(request)
            body = await self._body(request)
            with self._lock:
                self._gate()
                if body.get("protocol") != "v1":
                    raise _ApiError(422, "VALIDATION_ERROR", "protocol must be v1")
                if body.get("agent_slug") not in (self.setup.agent_slug, None, ""):
                    raise _ApiError(403, "FORBIDDEN", "agent_slug does not match the run token")
                self.state = "running"
                return {
                    "run": {
                        "id": self.run_id,
                        "attempt": self.attempt,
                        "trigger": self.setup.trigger,
                        "installation_id": self.installation_id,
                        "agent_slug": self.setup.agent_slug,
                        "agent_version": self.setup.agent_version,
                        "created_at": self.created_at.isoformat().replace("+00:00", "Z"),
                        "parent_run_id": None,
                        "input": self.setup.input,
                    },
                    "config": self.setup.config,
                    "mode": self.setup.mode,
                    "capabilities": sorted(self.capabilities),
                    "limits": {
                        "active_timeout_s": self.setup.active_timeout_s,
                        "max_input_wait_s": self.setup.max_input_wait_s,
                        "active_seconds_used": 0,
                    },
                    "heartbeat_interval_s": self.setup.heartbeat_interval_s,
                    "server_time": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                }

        @app.post("/sdk/v1/heartbeat")
        async def heartbeat(request: Request) -> dict[str, Any]:
            self._auth(request)
            with self._lock:
                out: dict[str, Any] = {
                    "cancel_requested": self.cancel_requested
                    or self.state in ("cancelling", "succeeded", "failed", "cancelled")
                }
                if self.refresh_token:
                    out["run_token"], self.refresh_token = self.refresh_token, None
                return out

        @app.post("/sdk/v1/events")
        async def events(request: Request) -> dict[str, Any]:
            self._auth(request)
            body = await self._body(request)
            items = body.get("events")
            if not isinstance(items, list) or not 1 <= len(items) <= 200:
                raise _ApiError(422, "VALIDATION_ERROR", "events must hold 1-200 items")
            with self._lock:
                self._gate(allow_cancelling=True)
                accepted, rejected = 0, []
                for ev in items:
                    cid = str(ev.get("client_event_id", "")) if isinstance(ev, dict) else ""
                    if not isinstance(ev, dict) or not 1 <= len(cid) <= 64:
                        rejected.append(
                            {
                                "client_event_id": cid,
                                "code": "VALIDATION_ERROR",
                                "message": "bad event",
                            }
                        )
                        continue
                    etype = ev.get("type")
                    if etype not in AGENT_EVENT_TYPES:
                        rejected.append(
                            {
                                "client_event_id": cid,
                                "code": "EVENT_TYPE_NOT_ALLOWED",
                                "message": f"agents may not send '{etype}' events",
                            }
                        )
                        continue
                    try:
                        EVENT_PAYLOAD_MODELS[str(etype)].model_validate(ev.get("payload"))
                    except ValidationError as exc:
                        rejected.append(
                            {
                                "client_event_id": cid,
                                "code": "VALIDATION_ERROR",
                                "message": str(exc)[:500],
                            }
                        )
                        continue
                    if cid not in self._event_ids:
                        self._event_ids.add(cid)
                        self.events.append(
                            {**ev, "attempt": self.attempt, "seq": len(self.events) + 1}
                        )
                    accepted += 1
                return {"accepted": accepted, "rejected": rejected}

        @app.post("/sdk/v1/result")
        async def result(request: Request) -> dict[str, Any]:
            self._auth(request)
            body = await self._body(request)
            if body.get("status") not in ("succeeded", "failed"):
                raise _ApiError(422, "VALIDATION_ERROR", "status must be succeeded or failed")
            with self._lock:
                self._gate(allow_cancelling=True)
                if any(r["attempt"] == self.attempt for r in self.results):
                    return {"recorded": False}
                self.results.append({**body, "attempt": self.attempt})
                if body["status"] == "succeeded":
                    self.state = "succeeded"
                elif (body.get("error") or {}).get(
                    "code"
                ) == "RUN_CANCELLED" or self.state == "cancelling":
                    self.state = "cancelled"
                else:
                    self.state = "failed"
                return {"recorded": True}

        # -- LLM (05 §3.2) --

        @app.post("/sdk/v1/llm/chat")
        async def chat(request: Request) -> dict[str, Any]:
            self._auth(request)
            body = await self._body(request)
            self._gate()
            profile = body.get("profile")
            if profile not in PROFILES:
                raise _ApiError(400, "UNKNOWN_PROFILE", f"unknown profile {profile!r}")
            self._need(f"llm:{profile}")
            messages = body.get("messages")
            if not isinstance(messages, list) or not 1 <= len(messages) <= 100:
                raise _ApiError(422, "VALIDATION_ERROR", "messages must hold 1-100 items")
            schema = body.get("response_schema")
            if self.setup.llm == "live":
                out = await self._live_chat(body)
            else:
                out = self._mock_chat(messages, schema)
            with self._lock:
                self.llm_calls.append(
                    {
                        "profile": profile,
                        **{k: out[k] for k in ("model", "cost_micros")},
                        "usage": out["usage"],
                    }
                )
            return out

        # -- tools (05 §3.3) --

        @app.get("/sdk/v1/tools")
        async def list_tools(request: Request) -> dict[str, Any]:
            self._auth(request)
            items = [
                t.public()
                for n, t in sorted(self.catalog.items())
                if f"tool:{n}" in self.capabilities
            ]
            return {"items": items}

        @app.post("/sdk/v1/tools/{tool}")
        async def call_tool(tool: str, request: Request) -> dict[str, Any]:
            self._auth(request)
            body = await self._body(request)
            self._gate()
            return self._call_tool(tool, body)

        # -- human (05 §3.4) --

        @app.post("/sdk/v1/human/requests")
        async def create_request(request: Request) -> dict[str, Any]:
            self._auth(request)
            body = await self._body(request)
            self._gate()
            self._need("input:ask")
            key = body.get("key")
            if not isinstance(key, str) or not KEY_RE.match(key) or key.startswith("policy:"):
                raise _ApiError(422, "VALIDATION_ERROR", "invalid key (policy: is reserved)")
            schema = body.get("schema")
            try:
                Draft202012Validator.check_schema(schema if isinstance(schema, dict) else None)
            except SchemaError as exc:
                raise _ApiError(422, "VALIDATION_ERROR", f"schema: {exc.message}") from exc
            if not isinstance(schema, dict):
                raise _ApiError(422, "VALIDATION_ERROR", "schema must be an object")
            timeout_s = body.get("timeout_s", 86400)
            if not isinstance(timeout_s, int) or timeout_s < 1:
                raise _ApiError(422, "VALIDATION_ERROR", "timeout_s must be a positive integer")
            with self._lock:
                req = self._open_request(
                    key=key,
                    kind="agent",
                    title=str(body.get("title", ""))[:200],
                    prompt=str(body.get("prompt", "")),
                    schema=schema,
                    preview=body.get("preview"),
                    consequence=body.get("consequence"),
                    timeout_s=timeout_s,
                )
                return self._public_request(req)

        @app.get("/sdk/v1/human/requests/{request_id}")
        async def get_request(request_id: str, request: Request) -> dict[str, Any]:
            self._auth(request)
            try:
                wait = max(0, min(25, int(request.query_params.get("wait", "0"))))
            except ValueError as exc:
                raise _ApiError(422, "VALIDATION_ERROR", "wait must be 0-25") from exc
            with self._lock:
                req = self._request_by_id(request_id)
                if req["kind"] != "policy":
                    self._need("input:ask")
            deadline = time.monotonic() + wait
            while True:
                with self._lock:
                    self._expire(req)
                    if req["state"] != "open" or time.monotonic() >= deadline:
                        return self._public_request(req)
                await asyncio.sleep(0.05)

        # -- actions (05 §3.5) --

        @app.post("/sdk/v1/actions/claim")
        async def claim(request: Request) -> dict[str, Any]:
            self._auth(request)
            body = await self._body(request)
            token, key = self._action_args(request, body)
            with self._lock:
                row = self.actions.get(key)
                if row is None:
                    self.actions[key] = {"state": "claimed", "token": token, "result": None}
                    return {"status": "claimed", "result": None}
                if row["state"] == "completed":
                    return {"status": "completed", "result": row["result"]}
                if row["token"] == token:
                    return {"status": "claimed", "result": None}
                return {"status": "in_doubt", "result": None}

        @app.post("/sdk/v1/actions/complete")
        async def complete(request: Request) -> dict[str, Any]:
            self._auth(request)
            body = await self._body(request)
            token, key = self._action_args(request, body)
            with self._lock:
                row = self.actions.get(key)
                if row is None:
                    raise _ApiError(404, "NOT_FOUND", "action was never claimed")
                if row["state"] != "completed":
                    if row["token"] != token and not body.get("force"):
                        raise _ApiError(409, "CONFLICT", "claim token does not match; pass force")
                    row.update(state="completed", result=body.get("result"), token=token)
                return {"status": "completed"}

        # -- knowledge (05 §3.6, P2) and agents (P3) --

        @app.post("/sdk/v1/knowledge/search")
        async def knowledge(request: Request) -> dict[str, Any]:
            self._auth(request)
            body = await self._body(request)
            self._gate()
            self._need("knowledge:search")
            query = body.get("query")
            top_k = body.get("top_k", 5)
            if not isinstance(query, str) or not 1 <= len(query) <= 2000:
                raise _ApiError(422, "VALIDATION_ERROR", "query must be 1-2000 chars")
            if not isinstance(top_k, int) or not 1 <= top_k <= 20:
                raise _ApiError(422, "VALIDATION_ERROR", "top_k must be 1-20")
            return {"passages": self._search(query, top_k)}

        @app.post("/sdk/v1/agents/start")
        async def agents_start(request: Request) -> dict[str, Any]:
            self._auth(request)
            body = await self._body(request)
            self._need(f"agents:start:{body.get('agent_slug')}")
            raise _ApiError(
                501, "NOT_IMPLEMENTED", "delegation is not emulated by the test kit yet (P3)"
            )

        @app.get("/sdk/v1/agents/runs/{run_id}")
        async def agents_run(run_id: str, request: Request) -> dict[str, Any]:
            self._auth(request)
            raise _ApiError(404, "NOT_FOUND", "no such child run")

        return app

    # --- route logic -------------------------------------------------------------------

    @staticmethod
    def _action_args(request: Request, body: dict[str, Any]) -> tuple[str, str]:
        token = request.headers.get("x-claim-token", "")
        key = body.get("key")
        if not token or len(token) > 128:
            raise _ApiError(422, "VALIDATION_ERROR", "X-Claim-Token header is required")
        if not isinstance(key, str) or not KEY_RE.match(key):
            raise _ApiError(422, "VALIDATION_ERROR", "invalid key")
        return token, key

    def _mock_chat(self, messages: list[Any], schema: Any) -> dict[str, Any]:
        completion = self._llm.complete(messages, schema if isinstance(schema, dict) else None)
        content = completion.content
        in_tok, out_tok = mock_usage(messages, content)
        usage = {"input_tokens": in_tok, "output_tokens": out_tok}
        parsed = completion.parsed
        if isinstance(schema, dict):
            errors = [e.message for e in Draft202012Validator(schema).iter_errors(parsed)][:3]
            if errors:
                raise _ApiError(
                    422,
                    "STRUCTURED_OUTPUT_INVALID",
                    "mock output does not match the response schema",
                    raw=content,
                    validation_errors=errors,
                    usage=usage,
                    cost_micros=0,
                    model="mock-1",
                    provider="mock",
                )
        return {
            "content": content,
            "parsed": parsed,
            "model": "mock-1",
            "usage": usage,
            "cost_micros": 0,
        }

    async def _live_chat(self, body: dict[str, Any]) -> dict[str, Any]:
        url = (self.setup.gateway_url or "http://localhost:8300").rstrip("/") + "/internal/v1/chat"
        token = os.environ.get("AM_INTERNAL_TOKEN", DEFAULT_INTERNAL_TOKEN)
        payload: dict[str, Any] = {
            k: body[k]
            for k in ("profile", "messages", "response_schema", "max_tokens", "temperature")
            if k in body
        }
        payload["metadata"] = {"run_id": self.run_id}
        try:
            async with httpx.AsyncClient(timeout=330) as client:
                resp = await client.post(
                    url, json=payload, headers={"Authorization": f"Bearer {token}"}
                )
        except httpx.HTTPError as exc:
            raise _ApiError(503, "MODEL_UNAVAILABLE", f"llm-gateway unreachable: {exc}") from exc
        data = resp.json()
        if resp.status_code >= 400:
            err = data.get("error", {})
            raise _ApiError(
                resp.status_code,
                err.get("code", "UPSTREAM_ERROR"),
                err.get("message", ""),
                **(err.get("details") or {}),
            )
        return {k: data.get(k) for k in ("content", "parsed", "model", "usage", "cost_micros")}

    def _check_backend(self, tool: ToolDescriptor) -> None:
        """05 §3.3 step 6: configurable installs need a connection for live-backed connectors."""
        if (
            self.setup.mode == "configurable"
            and tool.connector in LIVE_BACKEND_CONNECTORS
            and self.setup.connections is not None
            and tool.connector not in self.setup.connections
        ):
            raise _ApiError(
                409,
                "NEEDS_CONNECTION",
                f"connect your {tool.connector} account to use {tool.name}",
                connector=tool.connector,
            )

    def expire_request(self, request_id: str) -> None:
        """Expire an open input request now (used by the conformance suite)."""
        with self._lock:
            req = self._request_by_id(request_id)
            if req["state"] == "open":
                req["state"] = "expired"

    def _facts(self, tool: ToolDescriptor, args: dict[str, Any]) -> dict[str, Any]:
        if tool.name == "stripe.create_refund":
            return {"amount_cents": args.get("amount_cents")}
        return {}

    def _stats(self) -> PolicyStats:
        counted = [
            c
            for c in self.tool_calls
            if c.side_effect and c.status in ("ok", "reserved", "in_doubt")
        ]
        return PolicyStats(
            side_effects_today=len(counted),
            spent_cents_today=sum(c.amount_cents or 0 for c in counted),
        )

    def _record(
        self,
        tool: ToolDescriptor,
        args: dict[str, Any],
        key: str | None,
        decision: str,
        status: str,
        error_code: str | None = None,
        amount: int | None = None,
    ) -> ToolCallRecord:
        rec = ToolCallRecord(
            id=str(uuid.uuid4()),
            tool=tool.name,
            args=args,
            idempotency_key=key,
            side_effect=tool.side_effect,
            decision=decision,
            status=status,
            error_code=error_code,
            amount_cents=amount,
            attempt=self.attempt,
        )
        self.tool_calls.append(rec)
        return rec

    def _call_tool(self, name: str, body: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            tool = self.catalog.get(name)
            if tool is None:
                raise _ApiError(404, "UNKNOWN_TOOL", f"unknown tool {name}")
            args = body.get("args") or {}
            key = body.get("idempotency_key")
            if not isinstance(args, dict):
                raise _ApiError(422, "VALIDATION_ERROR", "args must be an object")
            if f"tool:{name}" not in self.capabilities:
                self._record(tool, args, key, "deny", "not_executed", "CAPABILITY_DENIED")
                raise _ApiError(403, "CAPABILITY_DENIED", f"capability tool:{name} is not granted")
            errors = [e.message for e in Draft202012Validator(tool.input_schema).iter_errors(args)]
            if errors:
                raise _ApiError(
                    422, "VALIDATION_ERROR", f"invalid args: {errors[0]}", errors=errors[:5]
                )
            if key is not None and (not isinstance(key, str) or not KEY_RE.match(key)):
                raise _ApiError(422, "VALIDATION_ERROR", "invalid idempotency_key")
            if tool.side_effect and key is None:
                raise _ApiError(422, "IDEMPOTENCY_KEY_REQUIRED", f"{name} needs an idempotency_key")
            self._check_backend(tool)

            facts = self._facts(tool, args)
            amount = facts.get(tool.monetary_fact) if tool.monetary_fact else None
            existing = None
            if tool.side_effect:
                # 05 §3.3 step 7.2: idempotent per (run, tool, idempotency_key); a retried
                # attempt reuses the existing row and the back end's idempotency.
                existing = next(
                    (
                        c
                        for c in self.tool_calls
                        if c.tool == name
                        and c.idempotency_key == key
                        and c.status in ("ok", "reserved", "in_doubt")
                    ),
                    None,
                )
            if existing is not None:
                rec = existing
            else:
                decision = self._policy(tool, args, key, facts) if tool.side_effect else "allow"
                rec = self._record(
                    tool,
                    args,
                    key,
                    decision,
                    "reserved" if tool.side_effect else "ok",
                    amount=amount if isinstance(amount, int) else None,
                )
        try:
            result = self._execute(tool, args, key)
        except _ApiError as exc:
            with self._lock:
                rec.status, rec.error_code = "error", exc.code
            raise
        with self._lock:
            rec.status = "ok"
        return {"result": result, "tool_call_id": rec.id}

    def _policy(
        self, tool: ToolDescriptor, args: dict[str, Any], key: str | None, facts: dict[str, Any]
    ) -> str:
        """Returns the decision to record (`allow`/`approved`) or raises the broker error."""
        now = datetime.now(UTC)
        d = evaluate_policy(self.setup.policy, tool, facts, self._stats(), now)
        if d.decision == "deny":
            self._record(tool, args, key, "deny", "not_executed", "POLICY_DENIED")
            raise _ApiError(
                403, "POLICY_DENIED", f"policy denied: {d.reason_code}", reason_code=d.reason_code
            )
        if d.decision == "allow":
            return "allow"
        effect_hash = sha256_hex({"tool": tool.name, "args": args, "idempotency_key": key})
        approval_key = f"policy:{tool.name}:{effect_hash[:16]}"
        req = self.input_requests.get(approval_key)
        if req is not None:
            self._expire(req)
        if req is None or req["state"] == "cancelled":
            req = self._open_request(
                key=approval_key,
                kind="policy",
                title=render_title(tool.approval_title, tool.name, args, facts),
                prompt=(
                    f"{self.setup.agent_name} wants to {tool.title.lower()}. Rule: {d.rule_text}."
                ),
                schema={
                    "type": "object",
                    "x-ui": "choices",
                    "required": ["choice"],
                    "additionalProperties": False,
                    "properties": {
                        "choice": {"type": "string", "enum": ["approve", "reject"]},
                        "comment": {"type": "string", "maxLength": 1000},
                    },
                },
                preview={
                    "blocks": [
                        {
                            "type": "kv",
                            "items": [
                                {"label": k, "value": str(v)} for k, v in redact_args(args).items()
                            ][:30],
                        }
                    ]
                },
                consequence=tool.consequence,
                timeout_s=self.setup.max_input_wait_s,
                tool=tool.name,
            )
            self._record(tool, args, key, "pending", "not_executed")
            raise _ApiError(409, "APPROVAL_PENDING", "approval pending", input_request_id=req["id"])
        if req["state"] == "open":
            raise _ApiError(409, "APPROVAL_PENDING", "approval pending", input_request_id=req["id"])
        if req["state"] == "expired":
            raise _ApiError(
                409, "APPROVAL_EXPIRED", "the approval request expired", input_request_id=req["id"]
            )
        if (req.get("answer") or {}).get("choice") != "approve":
            self._record(tool, args, key, "rejected", "not_executed")
            raise _ApiError(
                409, "ACTION_REJECTED", "the buyer rejected this action", input_request_id=req["id"]
            )
        again = evaluate_policy(self.setup.policy, tool, facts, self._stats(), now, approved=True)
        if again.decision == "deny":
            self._record(tool, args, key, "deny", "not_executed", "POLICY_DENIED")
            raise _ApiError(
                403,
                "POLICY_DENIED",
                f"policy denied: {again.reason_code}",
                reason_code=again.reason_code,
            )
        return "approved"

    def _execute(
        self, tool: ToolDescriptor, args: dict[str, Any], key: str | None
    ) -> dict[str, Any]:
        try:
            if tool.connector == "tax":
                if self.tax is None:
                    raise _ApiError(
                        422,
                        "TOOL_ERROR",
                        "tax tables are not available",
                        tool_code="PROVIDER_ERROR",
                    )
                fn = getattr(self.tax, tool.name.split(".", 1)[1])
                out: dict[str, Any] = fn(**args)
                return out
            result: dict[str, Any] = self.workspace.call_tool(tool.name, args, idempotency_key=key)
            return result
        except _ApiError:
            raise
        except Exception as exc:
            code = getattr(exc, "code", None)
            if code in ("NOT_FOUND", "INVALID_ARGS", "CONFLICT", "PROVIDER_ERROR"):
                raise _ApiError(
                    422, "TOOL_ERROR", getattr(exc, "message", str(exc)), tool_code=code
                ) from exc
            raise _ApiError(502, "UPSTREAM_ERROR", f"{type(exc).__name__}: {exc}") from exc

    def _search(self, query: str, top_k: int) -> list[dict[str, Any]]:
        words = set(re.findall(r"[a-z0-9]+", query.lower()))
        scored = []
        for doc in self.setup.documents:
            for i, chunk in enumerate(
                p for p in re.split(r"\n\s*\n", doc.get("content", "")) if p.strip()
            ):
                tokens = re.findall(r"[a-z0-9]+", chunk.lower())
                if not tokens:
                    continue
                overlap = sum(1 for t in tokens if t in words)
                if overlap:
                    scored.append(
                        (
                            overlap / math.sqrt(len(tokens)),
                            doc.get("filename", ""),
                            i,
                            chunk.strip(),
                        )
                    )
        scored.sort(key=lambda s: (-s[0], s[1], s[2]))
        return [
            {"ref": f"k{n}", "document_name": name, "text": text[:2000], "score": round(score, 4)}
            for n, (score, name, _, text) in enumerate(scored[:top_k], start=1)
        ]


__all__ = [
    "FakeBroker",
    "RunSetup",
    "ToolCallRecord",
    "canonical_json",
    "redact_args",
    "render_title",
    "sha256_hex",
]
