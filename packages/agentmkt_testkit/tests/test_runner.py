"""P1-NG-04: scenario loader, runner (retries, timeouts) and FakeBroker policy/approval paths."""

import textwrap
from pathlib import Path
from typing import Any

import pytest
import yaml
from agentmkt_testkit import ScenarioError, load_scenario, run_project
from agentmkt_testkit.runner import ProjectError

AGENT_CODE = """
import os
from agentmkt import Agent, AgentError, RunContext

agent = Agent()


@agent.run
async def run(ctx: RunContext) -> dict:
    mode = (ctx.input or {}).get("mode", "ok")
    attempt = int(os.environ["PLATFORM_ATTEMPT"])
    if mode == "crash" and attempt == 1:
        os._exit(3)
    if mode == "retryable" and attempt == 1:
        raise AgentError("TEMP", "try again", retryable=True)
    if mode == "fail":
        raise AgentError("NOPE", "no")
    if mode == "hang":
        import asyncio
        await asyncio.sleep(60)
    if mode == "ask":
        answer = await ctx.human.ask(
            "q:1", title="ok?", prompt="ok?", choices=["approve", "reject"]
        )
        return {"choice": answer.get("choice")}
    if mode == "reply":
        tickets = (await ctx.tools.call("helpdesk.list_tickets", {"limit": 1}))["tickets"]
        tid = tickets[0]["id"]
        await ctx.tools.call(
            "helpdesk.reply_ticket",
            {"ticket_id": tid, "body": "hi", "new_status": "pending"},
            idempotency_key=f"reply-{tid}",
        )
        return {"replied": tid, "attempt": attempt}
    return {"message": ctx.config.get("message"), "attempt": attempt}
"""


def make_project(tmp: Path, scenarios: dict[str, dict[str, Any]], **manifest: Any) -> Path:
    root = tmp / "proj"
    (root / "src" / "probe_agent").mkdir(parents=True)
    (root / "src" / "probe_agent" / "__init__.py").write_text("")
    (root / "src" / "probe_agent" / "__main__.py").write_text(
        "from .agent import agent\n\nagent.serve()\n"
    )
    (root / "src" / "probe_agent" / "agent.py").write_text(textwrap.dedent(AGENT_CODE))
    m: dict[str, Any] = {
        "schema_version": 1,
        "slug": "probe-agent",
        "name": "Probe",
        "version": "0.1.0",
        "summary": "probe",
        "description": "probe",
        "category": "other",
        "entrypoint_module": "probe_agent",
        "modes": ["ready_to_use", "configurable"],
        "permissions": {
            "llm_profiles": ["mock"],
            "tools": ["helpdesk.list_tickets", "helpdesk.reply_ticket"],
            "input": True,
        },
        "configuration_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"message": {"type": "string", "default": "hello"}},
        },
        "ready_to_use": {"defaults": {}},
    }
    m.update(manifest)
    (root / "agent.yaml").write_text(yaml.safe_dump(m))
    for name, sc in scenarios.items():
        d = root / "scenarios" / name
        d.mkdir(parents=True)
        (d / "scenario.yaml").write_text(yaml.safe_dump({"name": name, **sc}))
    return root


def one(tmp: Path, scenario: dict[str, Any], **manifest: Any) -> Any:
    outcomes = run_project(make_project(tmp, {"s": scenario}, **manifest), timeout_s=60)
    assert len(outcomes) == 1
    return outcomes[0]


def test_ok_with_config_defaults(tmp_path: Path) -> None:
    o = one(tmp_path, {"expect": {"result": {"message": "hello", "attempt": 1}}})
    assert o.passed, o.failures
    assert (o.run_state, o.attempts) == ("succeeded", 1)


def test_scenario_config_overrides_defaults(tmp_path: Path) -> None:
    o = one(tmp_path, {"config": {"message": "hey"}, "expect": {"result": {"message": "hey"}}})
    assert o.passed, o.failures


def test_crash_is_retried_like_the_platform(tmp_path: Path) -> None:
    o = one(tmp_path, {"input": {"mode": "crash"}, "expect": {"result": {"attempt": 2}}})
    assert o.passed, o.failures
    assert o.attempts == 2


def test_retryable_failure_is_retried(tmp_path: Path) -> None:
    o = one(tmp_path, {"input": {"mode": "retryable"}, "expect": {"result": {"attempt": 2}}})
    assert o.passed and o.attempts == 2


def test_non_retryable_failure(tmp_path: Path) -> None:
    o = one(
        tmp_path,
        {"input": {"mode": "fail"}, "expect": {"run_state": "failed", "error_code": "NOPE"}},
    )
    assert o.passed and o.attempts == 1


def test_failed_expectation_is_reported(tmp_path: Path) -> None:
    o = one(tmp_path, {"input": {"mode": "fail"}})
    assert not o.passed
    assert o.failures == ["run_state: expected succeeded, got failed (NOPE)"]


def test_timeout(tmp_path: Path) -> None:
    o = one(tmp_path, {"input": {"mode": "hang"}, "timeout_s": 3})
    assert not o.passed and o.error_code == "ACTIVE_TIMEOUT"
    assert "timed out after 3 s" in o.failures


def test_tool_calls_and_sandbox_state(tmp_path: Path) -> None:
    o = one(
        tmp_path,
        {
            "input": {"mode": "reply"},
            "expect": {
                "tool_calls": {
                    "must_include": [
                        {"tool": "helpdesk.reply_ticket", "status": "ok", "decision": "allow"}
                    ],
                    "max_counts": {"helpdesk.reply_ticket": 1},
                },
                "sandbox_state": [{"path": "tickets[id=t-1001].status", "equals": "pending"}],
            },
        },
    )
    assert o.passed, o.failures


def test_policy_approval_approved_and_rejected(tmp_path: Path) -> None:
    policy = {"approval_rules": [{"tool": "helpdesk.reply_ticket", "always": True}]}
    base = {"input": {"mode": "reply"}, "policy": policy}
    approved = one(
        tmp_path,
        {
            **base,
            "human": {
                "answers": [
                    {
                        "kind": "policy",
                        "tool": "helpdesk.reply_ticket",
                        "answer": {"choice": "approve"},
                    }
                ]
            },
            "expect": {
                "tool_calls": {
                    "must_include": [
                        {"tool": "helpdesk.reply_ticket", "decision": "approved", "status": "ok"}
                    ]
                },
                "input_requests": {"count": {"min": 1, "max": 1}},
            },
        },
    )
    assert approved.passed, approved.failures
    rejected = one(
        tmp_path / "r",
        {
            **base,
            "human": {"answers": [{"kind": "policy", "answer": {"choice": "reject"}}]},
            "expect": {
                "run_state": "failed",
                "error_code": "ACTION_REJECTED",
                "tool_calls": {
                    "must_include": [{"tool": "helpdesk.reply_ticket", "decision": "rejected"}]
                },
                "sandbox_state": [{"path": "tickets[id=t-1001].status", "equals": "open"}],
            },
        },
    )
    assert rejected.passed, rejected.failures


def test_policy_deny(tmp_path: Path) -> None:
    o = one(
        tmp_path,
        {
            "input": {"mode": "reply"},
            "policy": {"blocked_tools": ["helpdesk.reply_ticket"]},
            "expect": {"run_state": "failed", "error_code": "POLICY_DENIED"},
        },
    )
    assert o.passed, o.failures


def test_agent_question_answered_expired_and_fail_mode(tmp_path: Path) -> None:
    answered = one(
        tmp_path,
        {
            "input": {"mode": "ask"},
            "human": {"answers": [{"key_pattern": "q:*", "answer": {"choice": "reject"}}]},
            "expect": {"result": {"choice": "reject"}},
        },
    )
    assert answered.passed, answered.failures
    expired = one(
        tmp_path / "e",
        {
            "input": {"mode": "ask"},
            "expect": {"run_state": "failed", "error_code": "INPUT_TIMEOUT"},
        },
    )
    assert expired.passed, expired.failures
    strict = one(
        tmp_path / "f",
        {
            "input": {"mode": "ask"},
            "human": {"unanswered": "fail"},
            "expect": {"run_state": "failed"},
        },
    )
    assert not strict.passed and strict.failures == ["human: no scenario answer for q:1"]


def test_run_project_selection_and_errors(tmp_path: Path) -> None:
    root = make_project(tmp_path, {"a": {}, "b": {}})
    assert [o.name for o in run_project(root)] == ["a", "b"]
    assert [o.name for o in run_project(root, scenario="b")] == ["b"]
    with pytest.raises(ProjectError):
        run_project(root, scenario="zzz")
    (root / "agent.yaml").write_text("slug: [")
    with pytest.raises(ProjectError):
        run_project(root)


def test_invalid_scenario_file_is_a_failed_outcome(tmp_path: Path) -> None:
    root = make_project(tmp_path, {"good": {}})
    bad = root / "scenarios" / "bad"
    bad.mkdir()
    (bad / "scenario.yaml").write_text("name: other\n")
    outcomes = {o.name: o for o in run_project(root)}
    assert outcomes["good"].passed and not outcomes["bad"].passed


def test_load_scenario_errors(tmp_path: Path) -> None:
    d = tmp_path / "s1"
    d.mkdir()
    with pytest.raises(ScenarioError):
        load_scenario(d)
    (d / "scenario.yaml").write_text("- a list\n")
    with pytest.raises(ScenarioError):
        load_scenario(d)
    (d / "scenario.yaml").write_text("name: s1\nunknown: 1\n")
    with pytest.raises(ScenarioError):
        load_scenario(d)
    (d / "scenario.yaml").write_text("name: s1\n")
    assert load_scenario(d / "scenario.yaml").name == "s1"
