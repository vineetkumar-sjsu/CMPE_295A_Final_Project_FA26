"""Test support: a fake control-api and the SDK conformance target for the real broker.

`conformance_target()` runs the real broker app (HTTP, on a free local port) with:
- **control-api** faked in memory (`FakeControl`, the `/internal/v1` endpoints of 04 §3 the
  broker calls, with `am_policy.evaluate` for the policy step, as control-api uses it);
- **llm-gateway**: NG's real gateway app in mock mode;
- **demo-saas**: the real demo-saas app on a temporary data directory.

The upstreams are reached in-process through `RoutingTransport` (no extra ports). Run the
suite with:

    AGENTMKT_CONFORMANCE_TARGET=am_broker.testing:conformance_target \\
        uv run pytest --pyargs agentmkt_testkit.conformance

Imports of the other services happen inside the factory, so the broker image (which does not
ship them) can still import this module.
"""

from __future__ import annotations

import asyncio
import json
import re
import socket
import tempfile
import threading
import time
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from am_common.app import create_base_app
from am_common.errors import ApiError
from am_contracts.events import AGENT_EVENT_TYPES
from am_contracts.tools import ToolCatalog
from am_policy import PolicyStats, day_bounds
from am_policy import evaluate as evaluate_policy
from demo_saas_core import Workspace
from fastapi import APIRouter, FastAPI, Query, Request, Response
from fastapi.testclient import TestClient

from am_broker.settings import Settings

TOKEN = "conformance-internal-token-0123456789"  # noqa: S105 (test value)
RUN_TOKEN_KEY = "conformance-run-token-key-0123456789abcdef"  # noqa: S105 (test value)


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


class RoutingTransport(httpx.AsyncBaseTransport):
    """Dispatch by host name to in-process ASGI apps."""

    def __init__(self, apps: dict[str, Any]) -> None:
        self._t = {host: httpx.ASGITransport(app=app) for host, app in apps.items()}
        self.log: list[tuple[str, str, str]] = []  # (host, method, path) of every call

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.log.append((request.url.host, request.method, request.url.path))
        transport = self._t.get(request.url.host)
        if transport is None:
            raise httpx.ConnectError(f"no route to {request.url.host}", request=request)
        return await transport.handle_async_request(request)


# --- fake control-api ----------------------------------------------------------------------


class FakeRun:
    def __init__(self, **kw: Any) -> None:
        self.id: str = str(uuid.uuid4())
        self.tenant_id: str = str(uuid.uuid4())
        self.installation_id: str = str(uuid.uuid4())
        self.state = "preparing"
        self.attempt = 1
        self.cancel_requested = False
        self.enabled = True
        self.agent_slug: str = kw["agent_slug"]
        self.input: Any = kw.get("input")
        self.config: dict[str, Any] = kw.get("config") or {}
        self.mode: str = kw.get("mode", "ready_to_use")
        self.policy: dict[str, Any] = kw.get("policy") or {}
        self.connections: frozenset[str] | None = kw.get("connections")
        self.documents: list[dict[str, str]] = list(kw.get("documents") or [])
        self.workspace_id: str | None = kw.get("workspace_id")
        # connector -> SecretRef {ciphertext_b64, key_version, tenant_id, connector}: a connected
        # live connector with a secret is served by the live back end.
        self.secrets: dict[str, dict[str, Any]] = dict(kw.get("secrets") or {})
        self.created_at = _now()
        self.max_input_wait_s = 86400
        self.events: list[dict[str, Any]] = []
        self.results: list[dict[str, Any]] = []
        self.input_requests: dict[str, dict[str, Any]] = {}  # by key
        self.actions: dict[str, dict[str, Any]] = {}
        self.usage: list[dict[str, Any]] = []


class FakeControl:
    """In-memory control-api `/internal/v1` for broker tests (04 §3)."""

    def __init__(self, catalog: ToolCatalog) -> None:
        self.catalog = catalog
        self.runs: dict[str, FakeRun] = {}
        self.tool_calls: dict[str, dict[str, Any]] = {}
        self.lock = asyncio.Lock()
        self.app = self._build()

    # helpers

    def _run(self, run_id: str) -> FakeRun:
        run = self.runs.get(run_id)
        if run is None:
            raise ApiError(404, "NOT_FOUND", "Run not found")
        return run

    @staticmethod
    def _check_attempt(run: FakeRun, attempt: int) -> None:
        if attempt != run.attempt:
            raise ApiError(409, "ATTEMPT_SUPERSEDED", "This attempt is no longer current")

    def request_by_id(self, run: FakeRun, request_id: str) -> dict[str, Any]:
        for req in run.input_requests.values():
            if req["id"] == request_id:
                if req["state"] == "open" and _now() >= req["deadline"]:
                    req["state"] = "expired"
                return req
        raise ApiError(404, "NOT_FOUND", "Input request not found")

    @staticmethod
    def _status(req: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": req["id"],
            "state": req["state"],
            "answer": req["answer"],
            "deadline_at": _iso(req["deadline"]),
        }

    def _stats(self, run: FakeRun) -> PolicyStats:
        start, end = day_bounds(run.policy, _now())
        rows = [
            tc
            for tc in self.tool_calls.values()
            if tc["installation_id"] == run.installation_id
            and tc["side_effect"]
            and tc["status"] in ("ok", "reserved", "in_doubt")
            and start <= tc["created_at"] < end
        ]
        return PolicyStats(
            side_effects_today=len(rows),
            spent_cents_today=sum(int(tc.get("amount_cents") or 0) for tc in rows),
        )

    def _new_tool_call(self, run: FakeRun, body: dict[str, Any]) -> dict[str, Any]:
        tc = {
            **body,
            "id": str(uuid.uuid4()),
            "installation_id": run.installation_id,
            "created_at": _now(),
        }
        self.tool_calls[tc["id"]] = tc
        return tc

    def _build(self) -> FastAPI:
        app = create_base_app(service_name="fake-control", version="0")
        r = APIRouter(prefix="/internal/v1")

        @r.get("/runs/{run_id}/status")
        async def status(run_id: str) -> dict[str, Any]:
            run = self._run(run_id)
            return {
                "state": run.state,
                "current_attempt": run.attempt,
                "cancel_requested": run.cancel_requested,
                "installation_enabled": run.enabled,
                "installation_id": run.installation_id,
                "tenant_id": run.tenant_id,
            }

        @r.post("/runs/{run_id}/attempts/{attempt}/start")
        async def start(run_id: str, attempt: int) -> dict[str, Any]:
            run = self._run(run_id)
            self._check_attempt(run, attempt)
            if run.state not in ("preparing", "running"):
                raise ApiError(409, "RUN_CANCELLED", "The run is cancelled or finished")
            run.state = "running"
            return {
                "run": {
                    "id": run.id,
                    "attempt": run.attempt,
                    "trigger": "manual",
                    "installation_id": run.installation_id,
                    "tenant_id": run.tenant_id,
                    "agent_slug": run.agent_slug,
                    "agent_version": "1.0.0",
                    "created_at": _iso(run.created_at),
                    "parent_run_id": None,
                    "input": run.input,
                },
                "config": run.config,
                "mode": run.mode,
                "limits": {
                    "active_timeout_s": 600,
                    "max_input_wait_s": run.max_input_wait_s,
                    "active_seconds_used": 0,
                },
            }

        @r.post("/runs/{run_id}/attempts/{attempt}/heartbeat")
        async def heartbeat(run_id: str, attempt: int) -> dict[str, Any]:
            run = self._run(run_id)
            self._check_attempt(run, attempt)
            ended = run.state in ("succeeded", "failed", "cancelled")
            return {"cancel_requested": run.cancel_requested or not run.enabled or ended}

        @r.post("/runs/{run_id}/attempts/{attempt}/events")
        async def events(run_id: str, attempt: int, request: Request) -> dict[str, Any]:
            run = self._run(run_id)
            self._check_attempt(run, attempt)
            body = await request.json()
            rejected = []
            for ev in body["events"]:
                if ev["type"] not in AGENT_EVENT_TYPES:
                    rejected.append(
                        {
                            "client_event_id": ev["client_event_id"],
                            "code": "EVENT_TYPE_NOT_ALLOWED",
                            "message": "not an agent event type",
                        }
                    )
                else:
                    run.events.append(ev)
            return {"accepted": len(body["events"]) - len(rejected), "rejected": rejected}

        @r.post("/runs/{run_id}/attempts/{attempt}/result")
        async def result(run_id: str, attempt: int, request: Request) -> dict[str, Any]:
            run = self._run(run_id)
            self._check_attempt(run, attempt)
            body = await request.json()
            if run.state in ("succeeded", "failed", "cancelled"):
                return {"recorded": False, "state": run.state}
            run.results.append(body)
            if run.state == "cancelling":
                run.state = "cancelled"
            else:
                run.state = "succeeded" if body["status"] == "succeeded" else "failed"
            return {"recorded": True, "state": run.state}

        @r.post("/runs/{run_id}/input-requests")
        async def create_input_request(run_id: str, request: Request) -> dict[str, Any]:
            run = self._run(run_id)
            body = await request.json()
            self._check_attempt(run, body["attempt"])
            if run.state not in ("preparing", "running"):
                raise ApiError(409, "RUN_CANCELLED", "The run is cancelled or finished")
            existing = run.input_requests.get(body["key"])
            if existing is not None and existing["state"] != "cancelled":
                return {**self._status(existing), "created": False}
            wait = max(1, min(int(body["timeout_s"]), run.max_input_wait_s))
            req = {
                **body,
                "id": existing["id"] if existing else str(uuid.uuid4()),
                "state": "open",
                "answer": None,
                "deadline": _now() + timedelta(seconds=wait),
            }
            run.input_requests[body["key"]] = req
            return {**self._status(req), "created": True}

        @r.get("/runs/{run_id}/input-requests/by-key/{key}")
        async def by_key(run_id: str, key: str) -> dict[str, Any]:
            run = self._run(run_id)
            req = run.input_requests.get(key)
            if req is None:
                raise ApiError(404, "NOT_FOUND", "Input request not found")
            return self._status(self.request_by_id(run, req["id"]))

        @r.get("/runs/{run_id}/input-requests/{request_id}")
        async def wait_request(
            run_id: str, request_id: str, wait: int = Query(0, ge=0, le=25)
        ) -> dict[str, Any]:
            run = self._run(run_id)
            deadline = time.monotonic() + wait
            while True:
                req = self.request_by_id(run, request_id)
                if req["state"] != "open" or time.monotonic() >= deadline:
                    return self._status(req)
                await asyncio.sleep(0.05)

        @r.post("/runs/{run_id}/actions/claim")
        async def claim(run_id: str, request: Request) -> dict[str, Any]:
            run = self._run(run_id)
            body = await request.json()
            self._check_attempt(run, body["attempt"])
            row = run.actions.setdefault(
                body["key"], {"state": "claimed", "token": body["claim_token"], "result": None}
            )
            if row["state"] == "completed":
                return {"status": "completed", "result": row["result"]}
            return {"status": "claimed" if row["token"] == body["claim_token"] else "in_doubt"}

        @r.post("/runs/{run_id}/actions/complete")
        async def complete(run_id: str, request: Request) -> dict[str, Any]:
            run = self._run(run_id)
            body = await request.json()
            self._check_attempt(run, body["attempt"])
            row = run.actions.get(body["key"])
            if row is None:
                raise ApiError(404, "NOT_FOUND", "Action was never claimed")
            if row["state"] != "completed":
                if row["token"] != body["claim_token"] and not body.get("force"):
                    raise ApiError(409, "CONFLICT", "Claim token does not match")
                row.update(state="completed", result=body.get("result"))
            return {"status": "completed"}

        @r.post("/usage/llm", status_code=204)
        async def usage(request: Request) -> Response:
            body = await request.json()
            self._run(body["run_id"]).usage.append(body)
            return Response(status_code=204)

        @r.post("/tool-calls", status_code=201)
        async def record(request: Request) -> dict[str, Any]:
            body = await request.json()
            tc = self._new_tool_call(self._run(body["run_id"]), body)
            return {"tool_call_id": tc["id"]}

        @r.post("/tool-calls/{tool_call_id}/finish", status_code=204)
        async def finish(tool_call_id: str, request: Request) -> Response:
            tc = self.tool_calls.get(tool_call_id)
            if tc is None:
                raise ApiError(404, "NOT_FOUND", "Tool call not found")
            body = await request.json()
            if tc["status"] != body["status"]:
                if tc["status"] not in ("reserved", "in_doubt"):
                    raise ApiError(409, "CONFLICT", f"Tool call is {tc['status']}")
                tc.update(status=body["status"], error_code=body.get("error_code"))
            return Response(status_code=204)

        @r.get("/installations/{installation_id}/backends/{connector}")
        async def backends(installation_id: str, connector: str) -> dict[str, Any]:
            run = next(
                (x for x in self.runs.values() if x.installation_id == installation_id), None
            )
            if run is None:
                raise ApiError(404, "NOT_FOUND", "Installation not found")
            if not run.enabled:
                raise ApiError(409, "INSTALLATION_DISABLED", "The installation is paused")
            conn = self.catalog.connectors.get(connector)
            if conn is not None and conn.local:
                return {"backend": "local", "workspace_id": None, "secret": None}
            if conn is not None and conn.live_backend and run.mode == "configurable":
                if run.connections is not None and connector not in run.connections:
                    raise ApiError(
                        409,
                        "NEEDS_CONNECTION",
                        f"Connect {connector} first",
                        {"connector": connector},
                    )
                if connector in run.secrets:
                    return {
                        "backend": "live",
                        "workspace_id": None,
                        "secret": run.secrets[connector],
                    }
                # No secret given: a connected live connector is served by the sandbox.
            return {"backend": "sandbox", "workspace_id": run.workspace_id, "secret": None}

        @r.post("/policy/evaluate")
        async def policy_evaluate(request: Request) -> dict[str, Any]:
            body = await request.json()
            run = self._run(body["run_id"])
            async with self.lock:  # the per-installation advisory lock
                for tc in self.tool_calls.values():
                    if (
                        tc["run_id"] == run.id
                        and tc["tool"] == body["tool"]
                        and tc.get("idempotency_key") == body["idempotency_key"]
                        and tc["status"] in ("reserved", "ok", "in_doubt")
                    ):
                        return _decision("allow", tc["id"])
                approved = False
                if body.get("approved_input_request_id"):
                    req = self.request_by_id(run, body["approved_input_request_id"])
                    expected = f"policy:{body['tool']}:{body['effect_hash'][:16]}"
                    if (
                        req["state"] != "answered"
                        or (req["answer"] or {}).get("choice") != "approve"
                        or req["key"] != expected
                    ):
                        raise ApiError(409, "CONFLICT", "Not an approval of this effect")
                    approved = True
                tool = self.catalog.get(body["tool"])
                assert tool is not None
                d = evaluate_policy(
                    run.policy, tool, body["facts"], self._stats(run), _now(), approved=approved
                )
                if d.decision == "require_approval":
                    return _decision(
                        "require_approval", None, rule_text=d.rule_text, rule_index=d.rule_index
                    )
                amount = None
                if tool.monetary_fact and isinstance(body["facts"].get(tool.monetary_fact), int):
                    amount = body["facts"][tool.monetary_fact]
                tc = self._new_tool_call(
                    run,
                    {
                        "run_id": run.id,
                        "attempt": body["attempt"],
                        "tool": body["tool"],
                        "side_effect": True,
                        "backend": body["backend"],
                        "args_hash": body["args_hash"],
                        "args_redacted": body["args_redacted"],
                        "facts": body["facts"],
                        "idempotency_key": body["idempotency_key"],
                        "decision": ("approved" if approved else "allow")
                        if d.decision == "allow"
                        else "deny",
                        "status": "reserved" if d.decision == "allow" else "not_executed",
                        "error_code": d.reason_code,
                        "amount_cents": amount,
                    },
                )
                return _decision(
                    d.decision, tc["id"], reason_code=d.reason_code, rule_index=d.rule_index
                )

        @r.post("/knowledge/search")
        async def knowledge(request: Request) -> dict[str, Any]:
            body = await request.json()
            run = next(
                x for x in self.runs.values() if x.installation_id == body["installation_id"]
            )
            words = set(re.findall(r"[a-z0-9]+", body["query"].lower()))
            scored = []
            for doc in run.documents:
                text = doc["content"]
                hits = len(words & set(re.findall(r"[a-z0-9]+", text.lower())))
                scored.append((hits / max(1, len(words)), doc, text))
            scored.sort(key=lambda x: -x[0])
            return {
                "passages": [
                    {
                        "ref": f"k{i + 1}",
                        "document_id": str(uuid.uuid5(uuid.NAMESPACE_URL, doc["filename"])),
                        "document_name": doc["filename"],
                        "text": text,
                        "score": round(score, 4),
                    }
                    for i, (score, doc, text) in enumerate(scored[: body.get("top_k", 5)])
                ]
            }

        app.include_router(r)
        return app


def _decision(
    decision: str,
    tool_call_id: str | None,
    *,
    reason_code: str | None = None,
    rule_index: int | None = None,
    rule_text: str | None = None,
) -> dict[str, Any]:
    return {
        "decision": decision,
        "tool_call_id": tool_call_id,
        "reason_code": reason_code,
        "rule_index": rule_index,
        "rule_text": rule_text,
    }


# --- serving -------------------------------------------------------------------------------


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


class ServerThread:
    """Serve one ASGI app with uvicorn in a background thread."""

    def __init__(self, app: Any) -> None:
        self.port = free_port()
        self.server = uvicorn.Server(
            uvicorn.Config(
                app, host="127.0.0.1", port=self.port, log_level="warning", lifespan="on"
            )
        )
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> ServerThread:
        self.thread.start()
        deadline = time.monotonic() + 15
        while not self.server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("server did not start")
            time.sleep(0.02)
        return self

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


class BrokerHarness:
    """The real broker app plus FakeControl, the mock-mode gateway and a real demo-saas."""

    def __init__(
        self,
        *,
        status_cache_s: float = 0.0,
        apps: dict[str, Any] | None = None,
        master_keys: str = "",
        stripe_api_base: str = "http://stripe.invalid",
    ) -> None:
        from am_demo_saas.app import create_app as create_demo_saas
        from am_demo_saas.settings import Settings as DemoSaasSettings
        from am_llm_gateway.app import create_app as create_gateway
        from am_llm_gateway.settings import Settings as GatewaySettings

        from am_broker.app import create_app, create_internal_app, load_catalog

        self._tmp = tempfile.TemporaryDirectory(prefix="am-broker-test-")
        self.settings = Settings(
            internal_token=TOKEN,
            run_token_key=RUN_TOKEN_KEY,
            control_url="http://control",
            llm_gateway_url="http://llm-gateway",
            demo_saas_url="http://demo-saas",
            status_cache_s=status_cache_s,
            broker_master_keys=master_keys,
            stripe_api_base=stripe_api_base,  # never the real Stripe from tests
        )
        self.catalog = load_catalog(self.settings)
        self.control = FakeControl(self.catalog)
        demo_saas_app = create_demo_saas(
            DemoSaasSettings(internal_token=TOKEN, data_dir=self._tmp.name)
        )
        gateway = create_gateway(
            GatewaySettings(internal_token=TOKEN, data_dir=self._tmp.name, llm_provider_mode="mock")
        )
        self.transport = RoutingTransport(
            {
                "control": self.control.app,
                "llm-gateway": gateway,
                "demo-saas": demo_saas_app,
                **(apps or {}),
            }
        )
        self.server = ServerThread(create_app(self.settings, transport=self.transport)).start()
        self.internal = TestClient(
            create_internal_app(self.settings), headers={"Authorization": f"Bearer {TOKEN}"}
        )

    def create_workspace(self, dataset: str = "default") -> str:
        """Write the workspace file directly: demo-saas loads it lazily on first use, and its
        per-workspace asyncio locks then live in the broker server's event loop only."""
        ws = Workspace.from_dataset(dataset)
        path = Path(self._tmp.name) / "demo-saas" / f"{ws.workspace_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(ws.state()))
        return ws.workspace_id

    def workspace_state(self, workspace_id: str) -> dict[str, Any]:
        path = Path(self._tmp.name) / "demo-saas" / f"{workspace_id}.json"
        state: dict[str, Any] = json.loads(path.read_text())
        return state

    def mint(self, run: FakeRun, capabilities: Sequence[str], **kw: Any) -> str:
        r = self.internal.post(
            "/internal/v1/run-tokens",
            json={
                "run_id": run.id,
                "attempt": run.attempt,
                "tenant_id": run.tenant_id,
                "installation_id": run.installation_id,
                "agent_version_id": str(uuid.uuid4()),
                "agent_slug": run.agent_slug,
                "mode": run.mode,
                "capabilities": list(capabilities),
                **kw,
            },
        )
        r.raise_for_status()
        token: str = r.json()["token"]
        return token

    def close(self) -> None:
        self.server.stop()
        self.internal.close()
        self._tmp.cleanup()


class BrokerConformanceTarget:
    """`agentmkt_testkit.conformance.target.ConformanceTarget` for the real broker."""

    def __init__(self) -> None:
        self.h = BrokerHarness()

    def new_run(
        self,
        *,
        capabilities: Sequence[str],
        agent_slug: str = "conformance-agent",
        input: Any = None,
        config: dict[str, Any] | None = None,
        mode: str = "ready_to_use",
        policy: dict[str, Any] | None = None,
        connections: Sequence[str] | None = None,
        documents: Sequence[dict[str, str]] = (),
    ) -> Any:
        from agentmkt_testkit.conformance.target import RunHandle

        run = FakeRun(
            agent_slug=agent_slug,
            input=input,
            config=config,
            mode=mode,
            policy=policy,
            connections=frozenset(connections) if connections is not None else None,
            documents=documents,
            workspace_id=self.h.create_workspace(),
        )
        self.h.control.runs[run.id] = run
        token = self.h.mint(run, capabilities)
        return RunHandle(self.h.server.url, token, run.id, agent_slug)

    def _req(self, run: Any, input_request_id: str) -> dict[str, Any]:
        fake = self.h.control.runs[run.run_id]
        return self.h.control.request_by_id(fake, input_request_id)

    def answer(self, run: Any, input_request_id: str, answer: dict[str, Any]) -> None:
        self._req(run, input_request_id).update(state="answered", answer=answer)

    def expire(self, run: Any, input_request_id: str) -> None:
        self._req(run, input_request_id)["state"] = "expired"

    def cancel(self, run: Any) -> None:
        fake = self.h.control.runs[run.run_id]
        fake.cancel_requested = True
        fake.state = "cancelling"

    def close(self) -> None:
        self.h.close()


def conformance_target() -> BrokerConformanceTarget:
    return BrokerConformanceTarget()
