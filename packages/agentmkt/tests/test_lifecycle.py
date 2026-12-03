"""P1-NG-02: the run lifecycle and outcome table of 07 §3.2, against an in-memory broker."""

import asyncio
import json
import os
import signal
from collections.abc import Callable, Coroutine
from typing import Any

import httpx
import pytest
from agentmkt import (
    ActionRejected,
    Agent,
    AgentError,
    BrokerUnavailable,
    Cancelled,
    InputTimeout,
    ModelUnavailable,
    PermissionDenied,
    PolicyDenied,
    RunContext,
)
from agentmkt.testing import FakeBroker, VirtualClock, error, make_token
from pydantic import BaseModel

RunFn = Callable[[RunContext], Coroutine[Any, Any, Any]]


def env() -> dict[str, str]:
    return {
        "PLATFORM_BROKER_URL": "http://broker:8100",
        "PLATFORM_RUN_TOKEN": make_token("echo"),
        "PLATFORM_RUN_ID": "11111111-1111-4111-8111-111111111111",
        "PLATFORM_ATTEMPT": "1",
    }


async def run_agent(
    fn: RunFn, fb: FakeBroker | None = None, **models: Any
) -> tuple[int, FakeBroker]:
    fb = fb or FakeBroker()
    vc = VirtualClock()
    agent = Agent(**models)
    agent.run(fn)
    agent.transport = fb.transport()
    agent.broker_options = {"sleep": vc.sleep, "clock": vc.clock, "jitter": lambda: 0.0}
    code = await agent.lifecycle(env())
    return code, fb


def last_result(fb: FakeBroker) -> dict[str, Any]:
    assert len(fb.results) == 1
    return fb.results[0]


class Out(BaseModel):
    message: str
    attempt: int


class Cfg(BaseModel):
    message: str


class In(BaseModel):
    behaviour: str


# --- handshake -----------------------------------------------------------------


async def test_handshake_sends_protocol_version_and_slug_from_token() -> None:
    async def fn(ctx: RunContext) -> dict[str, Any]:
        assert ctx.run.agent_slug == "echo" and ctx.run.mode == "ready_to_use"
        assert ctx.capabilities == frozenset(
            {"llm:mock", "tool:helpdesk.list_tickets", "input:ask"}
        )
        assert ctx.input == {"behaviour": "ok"} and ctx.config == {"message": "hello"}
        return {}

    code, fb = await run_agent(fn)
    method, path, body = fb.calls[0]
    assert (method, path) == ("POST", "/sdk/v1/handshake")
    assert body["protocol"] == "v1" and body["agent_slug"] == "echo" and body["sdk_version"]
    assert code == 0


async def test_handshake_failure_exits_2_without_result() -> None:
    fb = FakeBroker()
    fb.on("POST", "/sdk/v1/handshake", lambda r: error(403, "FORBIDDEN"))

    async def fn(ctx: RunContext) -> dict[str, Any]:
        raise AssertionError("must not run")

    code, fb = await run_agent(fn, fb)
    assert code == 2 and fb.results == []


async def test_handshake_outage_exits_2() -> None:
    fb = FakeBroker()
    fb.down = True

    async def fn(ctx: RunContext) -> dict[str, Any]:
        return {}

    code, _ = await run_agent(fn, fb)
    assert code == 2


# --- outcome table ---------------------------------------------------------------


async def test_returns_model_succeeds() -> None:
    async def fn(ctx: RunContext) -> Out:
        return Out(message=ctx.config.message, attempt=ctx.run.attempt)

    code, fb = await run_agent(fn, config_model=Cfg, input_model=In, result_model=Out)
    assert code == 0
    assert last_result(fb) == {
        "status": "succeeded",
        "result": {"message": "hello", "attempt": 1},
        "error": None,
    }


async def test_returns_dict_succeeds() -> None:
    async def fn(ctx: RunContext) -> dict[str, Any]:
        return {"n": 1, "items": [1, 2]}

    code, fb = await run_agent(fn)
    assert code == 0 and last_result(fb)["result"] == {"n": 1, "items": [1, 2]}


@pytest.mark.parametrize("value", [None, 42, "text", [1, 2]])
async def test_returns_other_type_is_result_invalid(value: Any) -> None:
    async def fn(ctx: RunContext) -> Any:
        return value

    code, fb = await run_agent(fn)
    err = last_result(fb)["error"]
    assert code == 1 and err["code"] == "RESULT_INVALID" and err["retryable"] is False


async def test_result_model_mismatch_is_result_invalid() -> None:
    async def fn(ctx: RunContext) -> dict[str, Any]:
        return {"message": "x"}  # attempt missing

    code, fb = await run_agent(fn, result_model=Out)
    assert code == 1 and last_result(fb)["error"]["code"] == "RESULT_INVALID"


async def test_non_json_dict_is_result_invalid() -> None:
    async def fn(ctx: RunContext) -> dict[str, Any]:
        return {"x": object()}

    code, fb = await run_agent(fn)
    assert code == 1 and last_result(fb)["error"]["code"] == "RESULT_INVALID"


async def test_agent_error_uses_its_code() -> None:
    async def fn(ctx: RunContext) -> dict[str, Any]:
        raise AgentError("TEMP", "try again", retryable=True)

    code, fb = await run_agent(fn)
    assert code == 1
    assert last_result(fb)["error"] == {"code": "TEMP", "message": "try again", "retryable": True}


@pytest.mark.parametrize(
    ("exc", "code", "retryable"),
    [
        (PolicyDenied("SPEND_CAP_EXCEEDED"), "POLICY_DENIED", False),
        (ActionRejected(), "ACTION_REJECTED", False),
        (InputTimeout(), "INPUT_TIMEOUT", False),
        (PermissionDenied(), "CAPABILITY_DENIED", False),
        (BrokerUnavailable(), "BROKER_UNAVAILABLE", True),
        (ModelUnavailable(), "MODEL_UNAVAILABLE", True),
    ],
)
async def test_unhandled_sdk_errors(exc: AgentError, code: str, retryable: bool) -> None:
    async def fn(ctx: RunContext) -> dict[str, Any]:
        raise exc

    exit_code, fb = await run_agent(fn)
    err = last_result(fb)["error"]
    assert exit_code == 1 and (err["code"], err["retryable"]) == (code, retryable)


async def test_other_exception_is_agent_error_redacted_with_traceback_event(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def fn(ctx: RunContext) -> dict[str, Any]:
        raise ValueError("customer ann.smith@example.com has key sk_test_abcdef123")

    code, fb = await run_agent(fn)
    err = last_result(fb)["error"]
    assert code == 1 and err["code"] == "AGENT_ERROR" and err["retryable"] is False
    assert "ann.smith@example.com" not in err["message"] and "a***@example.com" in err["message"]
    assert "sk_test_abcdef123" not in err["message"]
    logs = [e for e in fb.events if e["type"] == "log" and e["payload"]["level"] == "error"]
    assert logs and "ValueError" in logs[0]["payload"]["fields"]["traceback"]
    assert "ann.smith@example.com" not in json.dumps(logs)
    assert "Traceback" in capsys.readouterr().err


async def test_error_message_is_capped_at_2000_chars() -> None:
    async def fn(ctx: RunContext) -> dict[str, Any]:
        raise ValueError("x" * 5000)

    _, fb = await run_agent(fn)
    assert len(last_result(fb)["error"]["message"]) == 2000


async def test_config_invalid_and_input_invalid_do_not_run() -> None:
    ran = False

    async def fn(ctx: RunContext) -> dict[str, Any]:
        nonlocal ran
        ran = True
        return {}

    class StrictCfg(BaseModel):
        missing: int

    code, fb = await run_agent(fn, config_model=StrictCfg)
    assert code == 1 and last_result(fb)["error"]["code"] == "CONFIG_INVALID"

    class StrictIn(BaseModel):
        needed: int

    code, fb = await run_agent(fn, input_model=StrictIn)
    assert code == 1 and last_result(fb)["error"]["code"] == "INPUT_INVALID"
    assert last_result(fb)["error"]["retryable"] is False and not ran


async def test_result_post_impossible_exits_2() -> None:
    fb = FakeBroker()

    def down(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=req)

    fb.on("POST", "/sdk/v1/result", down)

    async def fn(ctx: RunContext) -> dict[str, Any]:
        return {}

    code, _ = await run_agent(fn, fb)
    assert code == 2


# --- cancellation ----------------------------------------------------------------


async def test_heartbeat_cancel_requested_cancels_the_run() -> None:
    fb = FakeBroker()
    fb.on("POST", "/sdk/v1/heartbeat", lambda r: {"cancel_requested": True})

    async def fn(ctx: RunContext) -> dict[str, Any]:
        await asyncio.sleep(30)
        return {}

    code, fb = await asyncio.wait_for(run_agent(fn, fb), timeout=5)
    assert code == 1 and last_result(fb)["error"]["code"] == "RUN_CANCELLED"


async def test_heartbeat_refreshes_the_token() -> None:
    fb = FakeBroker()
    fb.on("POST", "/sdk/v1/heartbeat", lambda r: {"cancel_requested": False, "run_token": "fresh"})

    async def fn(ctx: RunContext) -> dict[str, Any]:
        await asyncio.sleep(0.1)
        assert ctx.mcp.headers() == {"Authorization": "Bearer fresh"}
        return {}

    code, fb = await run_agent(fn, fb)
    assert code == 0 and fb.tokens[-1] == "Bearer fresh"


async def test_sigterm_cancels_the_run() -> None:
    async def fn(ctx: RunContext) -> dict[str, Any]:
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(30)
        return {}

    code, fb = await asyncio.wait_for(run_agent(fn), timeout=5)
    assert code == 1 and last_result(fb)["error"]["code"] == "RUN_CANCELLED"


async def test_cancelled_from_broker_is_not_swallowed_by_except_exception() -> None:
    fb = FakeBroker()
    fb.on("POST", "/sdk/v1/tools/helpdesk.list_tickets", lambda r: error(409, "RUN_CANCELLED"))
    swallowed = False

    async def fn(ctx: RunContext) -> dict[str, Any]:
        nonlocal swallowed
        try:
            await ctx.tools.call("helpdesk.list_tickets", {})
        except Exception:
            swallowed = True
        return {"done": True}

    code, fb = await run_agent(fn, fb)
    assert not swallowed
    assert code == 1 and last_result(fb)["error"]["code"] == "RUN_CANCELLED"
    assert issubclass(Cancelled, asyncio.CancelledError) and not issubclass(Cancelled, Exception)


# --- entry point --------------------------------------------------------------------


def test_self_check(capsys: pytest.CaptureFixture[str]) -> None:
    agent = Agent()
    assert agent.main(["--self-check"]) == 0
    assert json.loads(capsys.readouterr().out) == {"sdk": "0.1.0", "protocol": "v1"}


def test_missing_env_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key in env():
        monkeypatch.delenv(key, raising=False)
    agent = Agent()

    @agent.run
    async def fn(ctx: RunContext) -> dict[str, Any]:
        return {}

    with pytest.raises(SystemExit) as exc:
        agent.serve([])
    assert exc.value.code == 2
    assert "agentmkt: missing env" in capsys.readouterr().err


def test_main_runs_lifecycle_with_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in env().items():
        monkeypatch.setenv(key, value)
    fb = FakeBroker()
    agent = Agent()
    agent.transport = fb.transport()

    @agent.run
    async def fn(ctx: RunContext) -> dict[str, Any]:
        return {"ok": True}

    assert agent.main([]) == 0
    assert fb.results[0]["result"] == {"ok": True}
