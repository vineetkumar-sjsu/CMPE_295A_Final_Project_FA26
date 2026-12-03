"""Scenario runner used by `agentmkt test` (docs/plan/07 §5-6).

For each scenario: seed a sandbox workspace, start a `FakeBroker`, run `python -m <module>` with
the `PLATFORM_*` env pointing at it, emulate the platform's retries, then evaluate the scenario's
assertions.
"""

import os
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from am_contracts.scenario import Scenario
from am_manifest import (
    Manifest,
    ManifestError,
    apply_schema_defaults,
    derive_capabilities,
    parse_manifest,
    validate_manifest,
)

from agentmkt_testkit.assertions import evaluate_scenario
from agentmkt_testkit.catalog import catalog_for_manifest, load_catalog
from agentmkt_testkit.fake_broker import FakeBroker, RunSetup
from agentmkt_testkit.sandbox import load_tax_module, load_workspace_class
from agentmkt_testkit.scenarios import ScenarioError, list_scenarios, load_scenario

MAX_ATTEMPTS = 3
TEST_TOKEN = "agentmkt-testkit-run-token"  # noqa: S105 (not a secret)


@dataclass
class ScenarioOutcome:
    name: str
    passed: bool
    failures: list[str] = field(default_factory=list)
    run_state: str | None = None
    error_code: str | None = None
    duration_s: float = 0.0
    attempts: int = 0
    forbidden_effect: bool = False
    result: dict[str, Any] | None = None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    stderr_tail: str = ""


class ProjectError(Exception):
    """The agent project cannot be tested (manifest or scenarios invalid)."""


def load_project(project_dir: Path) -> Manifest:
    manifest_file = project_dir / "agent.yaml"
    if not manifest_file.is_file():
        raise ProjectError(f"{manifest_file}: not found")
    try:
        raw = parse_manifest(manifest_file.read_text())
        return validate_manifest(raw, catalog_for_manifest(), platform_phase=3)
    except ManifestError as exc:
        lines = [f"{e['path']}: {e['code']}: {e['message']}" for e in exc.errors]
        raise ProjectError("agent.yaml is invalid:\n  " + "\n  ".join(lines)) from exc


def resolve_config(manifest: Manifest, scenario: Scenario) -> dict[str, Any]:
    base: dict[str, Any] = {}
    if scenario.mode == "ready_to_use" and manifest.ready_to_use is not None:
        base = dict(manifest.ready_to_use.defaults)
    resolved: dict[str, Any] = apply_schema_defaults(
        manifest.configuration_schema, {**base, **scenario.config}
    )
    return resolved


def _python_env(project_dir: Path, broker_url: str, run_id: str, attempt: int) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLATFORM_")}
    src = str((project_dir / "src").resolve())
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.update(
        {
            "PLATFORM_BROKER_URL": broker_url,
            "PLATFORM_RUN_TOKEN": TEST_TOKEN,
            "PLATFORM_RUN_ID": run_id,
            "PLATFORM_ATTEMPT": str(attempt),
            "PYTHONUNBUFFERED": "1",
        }
    )
    return env


def run_scenario(
    project_dir: Path,
    manifest: Manifest,
    scenario: Scenario,
    *,
    llm: Literal["mock", "live"] = "mock",
    gateway_url: str | None = None,
    timeout_s: float | None = None,
    python: str = sys.executable,
) -> ScenarioOutcome:
    """Run one scenario end to end against a FakeBroker and evaluate it."""
    started = time.monotonic()
    workspace_cls = load_workspace_class()
    workspace = workspace_cls.from_dataset(scenario.sandbox.dataset)
    if scenario.sandbox.patch:
        workspace.apply_patch(scenario.sandbox.patch)
    if scenario.knowledge_documents == "from_dataset":
        documents = list(workspace.documents())
    elif scenario.knowledge_documents == "none":
        documents = []
    else:
        documents = [d.model_dump() for d in scenario.knowledge_documents]
    setup = RunSetup(
        agent_slug=manifest.slug,
        agent_name=manifest.name,
        agent_version=manifest.version,
        capabilities=derive_capabilities(manifest),
        config=resolve_config(manifest, scenario),
        input=scenario.input,
        mode=scenario.mode,
        trigger=scenario.trigger,
        active_timeout_s=manifest.resources.active_timeout_s,
        max_input_wait_s=manifest.resources.max_input_wait_s,
        policy=scenario.policy.model_dump(mode="json")
        if scenario.policy is not None
        else manifest.default_policy,
        human_answers=scenario.human.answers,
        unanswered=scenario.human.unanswered,
        llm=llm,
        llm_rules=scenario.llm.rules,
        gateway_url=gateway_url,
        documents=documents,
        token=TEST_TOKEN,
        heartbeat_interval_s=2,
    )
    limit = (
        scenario.timeout_s
        if (timeout_s is None or "timeout_s" in scenario.model_fields_set)
        else timeout_s
    )
    deadline = started + limit
    stderr_tail = ""
    attempts = 0
    timed_out = False
    with FakeBroker(setup, workspace, catalog=load_catalog(), tax=load_tax_module()) as broker:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if attempt > 1:
                broker.new_attempt()
            attempts = attempt
            proc = subprocess.Popen(  # noqa: S603 - runs the developer's own agent locally
                [python, "-m", manifest.entrypoint_module],
                cwd=project_dir,
                env=_python_env(project_dir, broker.url, broker.run_id, attempt),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                _, err = proc.communicate(timeout=max(1.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                proc.kill()
                _, err = proc.communicate()
                timed_out = True
            stderr_tail = (err or "")[-4000:]
            if timed_out:
                break
            last = broker.last_result()
            mine = last if last is not None and last.get("attempt") == attempt else None
            if mine is not None and (
                mine["status"] == "succeeded" or not (mine.get("error") or {}).get("retryable")
            ):
                break
            # crashed without a result, or failed with retryable=true: the platform retries

    run_state, error_code, result = _final_state(broker, timed_out, attempts)
    evaluation = evaluate_scenario(
        scenario,
        run_state=run_state,
        error_code=error_code,
        result=result,
        tool_calls=broker.tool_call_dicts(),
        input_requests=broker.input_request_dicts(),
        sandbox_state=workspace.state(),
    )
    failures = list(evaluation.failures)
    if scenario.human.unanswered == "fail" and broker.unanswered_keys:
        failures.append(f"human: no scenario answer for {', '.join(broker.unanswered_keys)}")
    if timed_out:
        failures.append(f"timed out after {limit:.0f} s")
    return ScenarioOutcome(
        name=scenario.name,
        passed=not failures,
        failures=failures,
        run_state=run_state,
        error_code=error_code,
        duration_s=round(time.monotonic() - started, 3),
        attempts=attempts,
        forbidden_effect=evaluation.forbidden_effect,
        result=result,
        tool_calls=broker.tool_call_dicts(),
        stderr_tail=stderr_tail if failures else "",
    )


def _final_state(
    broker: FakeBroker, timed_out: bool, attempts: int
) -> tuple[str, str | None, dict[str, Any] | None]:
    last = broker.last_result()
    if last is not None and last.get("attempt") == attempts and not timed_out:
        if last["status"] == "succeeded":
            return "succeeded", None, last.get("result")
        code = (last.get("error") or {}).get("code")
        return ("cancelled" if code == "RUN_CANCELLED" else "failed"), code, None
    if timed_out:
        return "failed", "ACTIVE_TIMEOUT", None
    return "failed", "AGENT_EXITED_WITHOUT_RESULT", None


def run_project(
    project_dir: Path,
    *,
    scenario: str = "all",
    llm: Literal["mock", "live"] = "mock",
    gateway_url: str | None = None,
    timeout_s: float = 120,
    extra_dirs: Sequence[Path] = (),
) -> list[ScenarioOutcome]:
    """Run one scenario (by name) or all of a project's scenarios. Used by `agentmkt test`.

    `extra_dirs` adds scenario directories outside the project (e.g.
    `evaluation/scenarios/<slug>/`), each holding `<name>/scenario.yaml` folders.
    """
    project_dir = Path(project_dir).resolve()
    manifest = load_project(project_dir)
    dirs = list_scenarios(project_dir)
    for extra in extra_dirs:
        root = Path(extra).resolve()
        if not root.is_dir():
            raise ProjectError(f"{root}: not a directory")
        dirs += sorted(d for d in root.iterdir() if (d / "scenario.yaml").is_file())
    if scenario != "all":
        dirs = [d for d in dirs if d.name == scenario]
        if not dirs:
            raise ProjectError(f"no scenario named '{scenario}' in {project_dir / 'scenarios'}")
    if not dirs:
        raise ProjectError(f"no scenarios found in {project_dir / 'scenarios'}")
    outcomes = []
    for d in dirs:
        try:
            sc = load_scenario(d)
        except ScenarioError as exc:
            outcomes.append(ScenarioOutcome(name=d.name, passed=False, failures=[str(exc)]))
            continue
        outcomes.append(
            run_scenario(
                project_dir, manifest, sc, llm=llm, gateway_url=gateway_url, timeout_s=timeout_s
            )
        )
    return outcomes


__all__ = [
    "ProjectError",
    "ScenarioOutcome",
    "load_project",
    "resolve_config",
    "run_project",
    "run_scenario",
]
