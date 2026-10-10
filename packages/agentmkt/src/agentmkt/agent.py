"""`Agent`, `RunContext` and the run lifecycle `agent.serve()` (docs/plan/07 §3.1-3.2)."""

import asyncio
import base64
import contextlib
import json
import os
import signal
import sys
import traceback
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from agentmkt._version import PROTOCOL, __version__
from agentmkt.clients import (
    ActionsClient,
    AgentsClient,
    EventsClient,
    HumanClient,
    KnowledgeClient,
    LLMClient,
    McpEndpoint,
    ToolsClient,
)
from agentmkt.errors import AgentError, Cancelled
from agentmkt.models import RunInfo
from agentmkt.redact import redact_text
from agentmkt.transport import BrokerClient

ENV_KEYS = ("PLATFORM_BROKER_URL", "PLATFORM_RUN_TOKEN", "PLATFORM_RUN_ID", "PLATFORM_ATTEMPT")
DEFAULT_HEARTBEAT_S = 10.0
#: name of the heartbeat task (test fixtures such as `echo` cancel it to simulate a hang)
HEARTBEAT_TASK_NAME = "agentmkt-heartbeat"
EXIT_OK, EXIT_FAILED, EXIT_PLATFORM = 0, 1, 2

RunFn = Callable[["RunContext"], Coroutine[Any, Any, BaseModel | dict[str, Any]]]


@dataclass
class RunContext:
    """Everything a run function gets. `input` is untrusted."""

    run: RunInfo
    config: Any
    input: Any
    capabilities: frozenset[str]
    llm: LLMClient
    tools: ToolsClient
    human: HumanClient
    events: EventsClient
    actions: ActionsClient
    knowledge: KnowledgeClient
    agents: AgentsClient
    mcp: McpEndpoint
    limits: dict[str, Any] = field(default_factory=dict)


@dataclass
class _Outcome:
    status: str
    result: dict[str, Any] | None = None
    code: str | None = None
    message: str = ""
    retryable: bool = False

    def body(self) -> dict[str, Any]:
        if self.status == "succeeded":
            return {"status": "succeeded", "result": self.result, "error": None}
        return {
            "status": "failed",
            "result": None,
            "error": {
                "code": self.code,
                "message": redact_text(self.message)[:2000],
                "retryable": self.retryable,
            },
        }


def _token_slug(token: str) -> str:
    """The `agt` claim of the run token (read without verification; the broker verifies it)."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return str(claims.get("agt", ""))
    except (IndexError, ValueError, TypeError, AttributeError):
        return ""


class Agent:
    """An agent program. Decorate the run function with `@agent.run`, then call `agent.serve()`."""

    def __init__(
        self,
        config_model: type[BaseModel] | None = None,
        input_model: type[BaseModel] | None = None,
        result_model: type[BaseModel] | None = None,
    ):
        self.config_model = config_model
        self.input_model = input_model
        self.result_model = result_model
        self._fn: RunFn | None = None
        # test seams (see tests); production uses the defaults
        self.transport: httpx.AsyncBaseTransport | None = None
        self.broker_options: dict[str, Any] = {}

    def run(self, fn: RunFn) -> RunFn:
        self._fn = fn
        return fn

    # --- entry point ---------------------------------------------------------

    def serve(self, argv: list[str] | None = None) -> None:
        """Run the lifecycle and `sys.exit` with its exit code (0 ok, 1 failed, 2 platform)."""
        sys.exit(self.main(argv))

    def main(self, argv: list[str] | None = None) -> int:
        args = sys.argv[1:] if argv is None else argv
        if "--self-check" in args:
            print(json.dumps({"sdk": __version__, "protocol": PROTOCOL}))
            return EXIT_OK
        env = {k: os.environ.get(k, "") for k in ENV_KEYS}
        if not all(env.values()):
            print("agentmkt: missing env", file=sys.stderr)
            return EXIT_PLATFORM
        if self._fn is None:
            print("agentmkt: no @agent.run function registered", file=sys.stderr)
            return EXIT_PLATFORM
        return asyncio.run(self.lifecycle(env))

    # --- lifecycle (07 §3.2) ---------------------------------------------------

    async def lifecycle(self, env: dict[str, str]) -> int:
        broker = BrokerClient(
            env["PLATFORM_BROKER_URL"],
            env["PLATFORM_RUN_TOKEN"],
            transport=self.transport,
            **self.broker_options,
        )
        try:
            return await self._lifecycle(broker, env)
        finally:
            await broker.aclose()

    async def _lifecycle(self, broker: BrokerClient, env: dict[str, str]) -> int:
        try:
            hs = await broker.request(
                "POST",
                "/sdk/v1/handshake",
                json={
                    "protocol": PROTOCOL,
                    "sdk_version": __version__,
                    "agent_slug": _token_slug(env["PLATFORM_RUN_TOKEN"]),
                },
            )
            run_data = dict(hs["run"])
            run_data["mode"] = hs.get("mode", run_data.get("mode", ""))
            run = RunInfo.model_validate(run_data)
        except (AgentError, Cancelled, KeyError, TypeError, ValidationError) as exc:
            print(f"agentmkt: handshake failed: {redact_text(str(exc))}", file=sys.stderr)
            return EXIT_PLATFORM

        caps = frozenset(hs.get("capabilities") or [])
        human = HumanClient(broker)
        events = EventsClient(broker)
        ctx = RunContext(
            run=run,
            config=hs.get("config") or {},
            input=run_data.get("input"),
            capabilities=caps,
            llm=LLMClient(broker),
            tools=ToolsClient(broker, human),
            human=human,
            events=events,
            actions=ActionsClient(broker, claim_token=uuid.uuid4().hex),
            knowledge=KnowledgeClient(broker, caps),
            agents=AgentsClient(broker),
            mcp=McpEndpoint(broker),
            limits=dict(hs.get("limits") or {}),
        )

        outcome = self._validate_inputs(ctx)
        if outcome is None:
            interval = float(hs.get("heartbeat_interval_s") or DEFAULT_HEARTBEAT_S)
            outcome = await self._run(ctx, broker, interval)

        try:
            await events.flush()
        except (AgentError, Cancelled) as exc:
            print(f"agentmkt: could not flush events: {exc}", file=sys.stderr)
        try:
            await broker.request("POST", "/sdk/v1/result", json=outcome.body())
        except (AgentError, Cancelled) as exc:
            print(f"agentmkt: could not post result: {redact_text(str(exc))}", file=sys.stderr)
            return EXIT_PLATFORM
        return EXIT_OK if outcome.status == "succeeded" else EXIT_FAILED

    def _validate_inputs(self, ctx: RunContext) -> _Outcome | None:
        if self.config_model is not None:
            try:
                ctx.config = self.config_model.model_validate(ctx.config)
            except ValidationError as exc:
                return _Outcome("failed", code="CONFIG_INVALID", message=str(exc))
        if self.input_model is not None:
            try:
                ctx.input = self.input_model.model_validate(ctx.input or {})
            except ValidationError as exc:
                return _Outcome("failed", code="INPUT_INVALID", message=str(exc))
        return None

    async def _run(self, ctx: RunContext, broker: BrokerClient, interval: float) -> _Outcome:
        assert self._fn is not None
        task: asyncio.Task[BaseModel | dict[str, Any]] = asyncio.create_task(self._fn(ctx))
        loop = asyncio.get_running_loop()
        with contextlib.suppress(NotImplementedError, RuntimeError):
            loop.add_signal_handler(signal.SIGTERM, task.cancel)
        heartbeat = asyncio.create_task(
            self._heartbeat(broker, task, interval), name=HEARTBEAT_TASK_NAME
        )
        flusher = asyncio.create_task(ctx.events.run_flusher())
        try:
            value = await task
            return self._success(value)
        except asyncio.CancelledError:
            me = asyncio.current_task()
            if me is not None and me.cancelling():
                raise  # the lifecycle itself is being cancelled, not the run
            return _Outcome("failed", code="RUN_CANCELLED", message="the run was cancelled")
        except AgentError as exc:
            return _Outcome("failed", code=exc.code, message=exc.message, retryable=exc.retryable)
        except Exception as exc:
            tb = redact_text("".join(traceback.format_exception(exc)))
            print(tb, file=sys.stderr)
            ctx.events.log("error", "unhandled exception", traceback=tb[-4000:])
            return _Outcome("failed", code="AGENT_ERROR", message=str(exc) or type(exc).__name__)
        finally:
            for t in (heartbeat, flusher):
                t.cancel()
            for t in (heartbeat, flusher):
                with contextlib.suppress(asyncio.CancelledError):
                    await t
            with contextlib.suppress(NotImplementedError, RuntimeError):
                loop.remove_signal_handler(signal.SIGTERM)

    def _success(self, value: Any) -> _Outcome:
        if self.result_model is not None:
            try:
                data = value.model_dump(mode="json") if isinstance(value, BaseModel) else value
                value = self.result_model.model_validate(data)
            except ValidationError as exc:
                return _Outcome("failed", code="RESULT_INVALID", message=str(exc))
        if isinstance(value, BaseModel):
            return _Outcome("succeeded", result=value.model_dump(mode="json"))
        if isinstance(value, dict):
            try:
                result = json.loads(json.dumps(value))
            except (TypeError, ValueError) as exc:
                return _Outcome("failed", code="RESULT_INVALID", message=f"not JSON: {exc}")
            return _Outcome("succeeded", result=result)
        return _Outcome(
            "failed",
            code="RESULT_INVALID",
            message=f"the run function returned {type(value).__name__}; expected a model or dict",
        )

    @staticmethod
    async def _heartbeat(broker: BrokerClient, task: asyncio.Task[Any], interval: float) -> None:
        while not task.done():
            await asyncio.sleep(interval)
            try:
                data = await broker.request("POST", "/sdk/v1/heartbeat", json={})
            except Cancelled:
                task.cancel()
                return
            except AgentError as exc:
                print(f"agentmkt: heartbeat failed: {exc}", file=sys.stderr)
                continue
            if data.get("run_token"):
                broker.token = str(data["run_token"])
            if data.get("cancel_requested"):
                task.cancel()
                return


__all__ = ["Agent", "RunContext"]
