"""P1-NG-05: the `agentmkt` CLI (docs/plan/07 §2, §5)."""

import io
import json
import os
import stat
import sys
import tarfile
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
import yaml
from agentmkt_cli import main as cli_main
from agentmkt_cli.bundle import build_bundle, collect_files, sha256
from agentmkt_cli.config import credentials_path
from agentmkt_cli.main import cli
from am_contracts.scenario import Scenario
from click.testing import CliRunner

API = "http://api.test"


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(cli_main, "sleep", lambda s: None)


def run(*args: str, input: str | None = None) -> Any:
    return CliRunner().invoke(cli, list(args), input=input, catch_exceptions=False)


def make_project(tmp_path: Path, template: str = "helpdesk", slug: str = "my-agent") -> Path:
    target = tmp_path / slug
    result = run("init", slug, "--template", template, "--dir", str(target))
    assert result.exit_code == 0, result.output
    return target


def logged_in() -> None:
    path = credentials_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"api_url": API, "token": "amp_test"}))


def version(build: str, cert: str = "not_required", **extra: Any) -> dict[str, Any]:
    return {
        "id": "11111111-1111-4111-8111-111111111111",
        "agent_slug": "my-agent",
        "version": "0.1.0",
        "build_state": build,
        "build_error": None,
        "build_log_tail": None,
        "cert_state": cert,
        "image_digest": "sha256:" + "a" * 64 if build == "built" else None,
        "capabilities": [],
        "created_at": "2026-12-01T17:03:00Z",
        "published_at": None,
        "certification": None,
        **extra,
    }


# --- init + validate ----------------------------------------------------------------------


@pytest.mark.parametrize("template", ["basic", "helpdesk"])
def test_init_then_validate_passes(tmp_path: Path, template: str) -> None:
    project = make_project(tmp_path, template)
    module = "my_agent"
    for rel in (
        "agent.yaml",
        "pyproject.toml",
        "README.md",
        f"src/{module}/__init__.py",
        f"src/{module}/__main__.py",
        f"src/{module}/agent.py",
        "scenarios/default/scenario.yaml",
    ):
        assert (project / rel).is_file(), rel
    for phase in ("1", "3"):
        result = run("validate", str(project), "--phase", phase)
        assert result.exit_code == 0, result.output
        assert "OK my-agent 0.1.0" in result.output
    scenario = Scenario.model_validate(
        yaml.safe_load((project / "scenarios/default/scenario.yaml").read_text())
    )
    assert scenario.name == "default" and scenario.expect.run_state == "succeeded"
    compile((project / f"src/{module}/agent.py").read_text(), "agent.py", "exec")


def test_init_helpdesk_scenario_uses_per_evidence_and_key_pattern(tmp_path: Path) -> None:
    project = make_project(tmp_path, "helpdesk")
    scenario = Scenario.model_validate(
        yaml.safe_load((project / "scenarios/default/scenario.yaml").read_text())
    )
    assert scenario.llm.rules[0].respond.per_evidence is not None
    assert scenario.human.answers[0].key_pattern == "replies:*"


def test_init_agent_modules_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for template in ("basic", "helpdesk"):
        project = make_project(tmp_path / template, template)
        monkeypatch.syspath_prepend(str(project / "src"))
        mod = __import__("my_agent.agent", fromlist=["agent"])
        assert mod.agent._fn is not None
        for name in [m for m in sys.modules if m.startswith("my_agent")]:
            del sys.modules[name]


def test_init_refuses_non_empty_dir_and_bad_slug(tmp_path: Path) -> None:
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "file").write_text("hi")
    assert run("init", "my-agent", "--dir", str(tmp_path / "x")).exit_code == 1
    assert run("init", "Bad_Slug", "--dir", str(tmp_path / "y")).exit_code == 2
    assert run("init", "my-agent", "--template", "nope").exit_code == 2


def test_validate_reports_errors(tmp_path: Path) -> None:
    project = make_project(tmp_path, "basic")
    manifest = yaml.safe_load((project / "agent.yaml").read_text())
    manifest["permissions"]["llm_profiles"] = ["gpt-9"]
    manifest["entrypoint_module"] = "missing_mod"
    (project / "agent.yaml").write_text(yaml.safe_dump(manifest))
    (project / "setup.py").write_text("")  # not bundled (top-level files are allow-listed)
    result = run("validate", str(project))
    assert result.exit_code == 1
    assert "/entrypoint_module: ENTRYPOINT_MISSING:" in result.output
    assert "/permissions/llm_profiles/0: UNKNOWN_LLM_PROFILE:" in result.output
    out = run("--json", "validate", str(project))
    data = json.loads(out.stdout)
    assert out.exit_code == 1 and data["valid"] is False and len(data["errors"]) == 2


def test_validate_rejects_bad_build_config(tmp_path: Path) -> None:
    project = make_project(tmp_path, "basic")
    (project / "pyproject.toml").write_text('[project]\nname="x"\nversion="0.1.0"\n')
    result = run("validate", str(project))
    assert result.exit_code == 1 and "BUILD_CONFIG_NOT_ALLOWED" in result.output


def test_validate_missing_project(tmp_path: Path) -> None:
    result = run("validate", str(tmp_path))
    assert result.exit_code == 1 and "BUNDLE_INVALID" in result.output


def test_validate_without_catalog_warns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path, "helpdesk")
    monkeypatch.setattr(cli_main, "load_catalog", lambda start: (None, None))
    result = run("validate", str(project))
    assert result.exit_code == 0
    assert "tool names were not checked" in result.output


def test_validate_with_catalog_checks_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = make_project(tmp_path, "helpdesk")
    catalog = {"tools": [{"name": "helpdesk.list_tickets", "phase": 1}]}
    monkeypatch.setattr(cli_main, "load_catalog", lambda start: (catalog, Path("x")))
    result = run("validate", str(project))
    assert result.exit_code == 1 and "UNKNOWN_TOOL" in result.output


# --- package ------------------------------------------------------------------------------------


def test_package_is_deterministic(tmp_path: Path) -> None:
    project = make_project(tmp_path, "helpdesk")
    first = run("--json", "package", str(project))
    assert first.exit_code == 0, first.output
    a = json.loads(first.stdout)
    os.utime(project / "agent.yaml", (1, 1))  # mtimes must not matter
    second = json.loads(
        run("--json", "package", str(project), "--out", str(tmp_path / "out")).stdout
    )
    assert a["sha256"] == second["sha256"] and a["size"] == second["size"]
    assert Path(a["path"]).name == "my-agent-0.1.0.tar.gz"
    assert sha256(Path(a["path"]).read_bytes()) == a["sha256"]
    text = run("package", str(project)).output
    assert "sha256" in text and a["sha256"] in text


def test_bundle_contents_and_exclusions(tmp_path: Path) -> None:
    project = make_project(tmp_path, "basic")
    (project / "tests").mkdir()
    (project / "tests" / "test_x.py").write_text("")
    (project / "src" / "my_agent" / "__pycache__").mkdir()
    (project / "src" / "my_agent" / "__pycache__" / "a.pyc").write_bytes(b"x")
    (project / "src" / "my_agent" / ".hidden").write_text("x")
    (project / "src" / "my_agent" / "run.sh").write_text("#!/bin/sh\n")
    (project / "src" / "my_agent" / "run.sh").chmod(0o755)
    (project / ".env").write_text("SECRET=1")
    (project / "dist").mkdir()
    data = build_bundle(project)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        members = tar.getmembers()
    names = [m.name for m in members]
    assert names == sorted(names)
    assert set(names) == {
        "README.md",
        "agent.yaml",
        "pyproject.toml",
        "scenarios/default/scenario.yaml",
        "src/my_agent/__init__.py",
        "src/my_agent/__main__.py",
        "src/my_agent/agent.py",
        "src/my_agent/run.sh",
    }
    for m in members:
        assert (m.mtime, m.uid, m.gid) == (0, 0, 0)
        assert m.mode == (0o755 if m.name.endswith("run.sh") else 0o644)
    assert data[4:8] == b"\x00\x00\x00\x00"  # gzip mtime 0
    assert set(collect_files(project)) == set(names)


def test_package_without_manifest_fails(tmp_path: Path) -> None:
    assert run("package", str(tmp_path)).exit_code == 1


# --- login / logout ------------------------------------------------------------------------------


@respx.mock
def test_login_saves_credentials_with_mode_0600() -> None:
    route = respx.post(f"{API}/api/v1/auth/cli-token").mock(
        return_value=httpx.Response(
            201,
            json={
                "id": "t1",
                "name": "cli-host",
                "created_at": "2026-12-01T00:00:00Z",
                "token": "amp_abc",
            },
        )
    )
    result = run("login", "--api-url", API, "--email", "dev@demo.local", input="secret-pw\n")
    assert result.exit_code == 0, result.output
    assert "secret-pw" not in result.output
    body = json.loads(route.calls[0].request.content)
    assert body["email"] == "dev@demo.local" and body["password"] == "secret-pw"
    assert body["token_name"].startswith("cli-")
    path = credentials_path()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text()) == {"api_url": API, "token": "amp_abc"}
    assert run("logout").exit_code == 0 and not path.exists()
    assert "Not logged in" in run("logout").output


@respx.mock
def test_login_failure_exits_1() -> None:
    respx.post(f"{API}/api/v1/auth/cli-token").mock(
        return_value=httpx.Response(
            401, json={"error": {"code": "INVALID_CREDENTIALS", "message": "no"}}
        )
    )
    result = run("login", "--api-url", API, "--email", "a@b.c", input="pw\n")
    assert result.exit_code == 1 and "INVALID_CREDENTIALS" in result.output
    assert not credentials_path().exists()


# --- publish / status ----------------------------------------------------------------------------


@respx.mock
def test_publish_polls_until_built(tmp_path: Path) -> None:
    project = make_project(tmp_path, "helpdesk")
    logged_in()
    upload = respx.post(f"{API}/api/v1/developer/versions").mock(
        return_value=httpx.Response(202, json=version("pending"))
    )
    polls = iter([version("building"), version("building"), version("built")])
    poll = respx.get(f"{API}/api/v1/developer/versions/11111111-1111-4111-8111-111111111111").mock(
        side_effect=lambda req: httpx.Response(200, json=next(polls))
    )
    result = run("publish", str(project))
    assert result.exit_code == 0, result.output
    assert poll.call_count == 3
    request = upload.calls[0].request
    assert request.headers["Authorization"] == "Bearer amp_test"
    assert b'name="bundle"' in request.content
    assert "build  built" in result.output


@respx.mock
def test_publish_waits_for_certification(tmp_path: Path) -> None:
    project = make_project(tmp_path, "basic")
    logged_in()
    respx.post(f"{API}/api/v1/developer/versions").mock(
        return_value=httpx.Response(202, json=version("pending", "pending"))
    )
    polls = iter([version("built", "running"), version("built", "failed")])
    respx.get(url__regex=rf"{API}/api/v1/developer/versions/.*").mock(
        side_effect=lambda req: httpx.Response(200, json=next(polls))
    )
    result = run("publish", str(project))
    assert result.exit_code == 1 and "cert   failed" in result.output


@respx.mock
def test_publish_build_failed_exits_1(tmp_path: Path) -> None:
    project = make_project(tmp_path, "basic")
    logged_in()
    respx.post(f"{API}/api/v1/developer/versions").mock(
        return_value=httpx.Response(
            202,
            json=version(
                "failed", build_error="dependency x has no wheel", build_log_tail="l1\nl2"
            ),
        )
    )
    result = run("publish", str(project))
    assert result.exit_code == 1 and "dependency x has no wheel" in result.output


@respx.mock
def test_publish_no_wait_and_rejection(tmp_path: Path) -> None:
    project = make_project(tmp_path, "basic")
    logged_in()
    route = respx.post(f"{API}/api/v1/developer/versions")
    route.mock(return_value=httpx.Response(202, json=version("pending")))
    result = run("--json", "publish", str(project), "--no-wait")
    assert result.exit_code == 0 and json.loads(result.stdout)["build_state"] == "pending"
    route.mock(
        return_value=httpx.Response(
            409, json={"error": {"code": "VERSION_EXISTS", "message": "exists", "details": {}}}
        )
    )
    result = run("publish", str(project))
    assert result.exit_code == 1 and "VERSION_EXISTS" in result.output


def test_publish_requires_login_and_valid_project(tmp_path: Path) -> None:
    project = make_project(tmp_path, "basic")
    result = run("publish", str(project))
    assert result.exit_code == 1 and "not logged in" in result.output
    (project / "agent.yaml").write_text("slug: [")
    assert run("publish", str(project)).exit_code == 1


@respx.mock
def test_status_lists_versions() -> None:
    logged_in()
    respx.get(f"{API}/api/v1/developer/agents/my-agent").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "a1",
                "slug": "my-agent",
                "name": "My Agent",
                "listed": True,
                "latest_version": {"id": "v2", "version": "0.2.0"},
                "versions": [
                    {
                        "id": "v2",
                        "version": "0.2.0",
                        "build_state": "built",
                        "cert_state": "passed",
                        "created_at": "x",
                    },
                    {
                        "id": "v1",
                        "version": "0.1.0",
                        "build_state": "failed",
                        "cert_state": "not_required",
                        "created_at": "x",
                    },
                ],
            },
        )
    )
    result = run("status", "my-agent")
    assert result.exit_code == 0
    assert (
        "0.2.0" in result.output
        and "build=built" in result.output
        and "cert=passed" in result.output
    )
    respx.get(f"{API}/api/v1/developer/agents/nope").mock(
        return_value=httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "x"}})
    )
    assert run("status", "nope").exit_code == 1


def test_api_url_option_overrides_credentials() -> None:
    logged_in()
    with respx.mock:
        respx.get("http://other.test/api/v1/developer/agents/x").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "a",
                    "slug": "x",
                    "name": "X",
                    "listed": False,
                    "latest_version": None,
                    "versions": [],
                },
            )
        )
        result = run("--api-url", "http://other.test", "status", "x")
    assert result.exit_code == 0 and "no versions" in result.output


# --- test ---------------------------------------------------------------------------------------


@dataclass
class FakeOutcome:
    name: str
    passed: bool
    failures: list[str] = field(default_factory=list)
    run_state: str | None = "succeeded"
    error_code: str | None = None
    duration_s: float = 0.1


def install_fake_runner(
    monkeypatch: pytest.MonkeyPatch, outcomes: list[FakeOutcome], calls: list[Any]
) -> None:
    module = types.ModuleType("agentmkt_testkit.runner")

    def run_project(project_dir: Path, **kwargs: Any) -> list[FakeOutcome]:
        calls.append((project_dir, kwargs))
        return outcomes

    module.run_project = run_project  # type: ignore[attr-defined]
    module.ProjectError = type("ProjectError", (Exception,), {})  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agentmkt_testkit.runner", module)


def test_test_command_all_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Any] = []
    install_fake_runner(
        monkeypatch, [FakeOutcome("default", True), FakeOutcome("other", True)], calls
    )
    result = run("test", str(tmp_path))
    assert result.exit_code == 0
    assert "PASS default" in result.output and "2/2 scenarios passed" in result.output
    assert calls[0][1] == {
        "scenario": "all",
        "llm": "mock",
        "gateway_url": None,
        "timeout_s": 120.0,
        "extra_dirs": (),
    }


def test_test_command_failure_and_live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Any] = []
    outcomes = [
        FakeOutcome(
            "bad", False, ["tool_calls.must_include[0]: no matching call"], "failed", "AGENT_ERROR"
        )
    ]
    install_fake_runner(monkeypatch, outcomes, calls)
    result = run("test", str(tmp_path), "--scenario", "bad", "--llm", "live", "--timeout", "30")
    assert result.exit_code == 1
    assert "FAIL bad" in result.output and "    tool_calls.must_include[0]" in result.output
    assert calls[0][1] == {
        "scenario": "bad",
        "llm": "live",
        "gateway_url": "http://localhost:8300",
        "timeout_s": 30.0,
        "extra_dirs": (),
    }
    data = json.loads(run("--json", "test", str(tmp_path)).stdout)
    assert data[0]["name"] == "bad" and data[0]["passed"] is False


def test_test_command_without_testkit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "agentmkt_testkit.runner", None)
    result = run("test", str(tmp_path))
    assert result.exit_code == 1 and "test kit is not available" in result.output


def test_version_and_usage_errors() -> None:
    assert run("--version").exit_code == 0
    assert run("no-such-command").exit_code == 2
    assert run("validate", "--phase", "9").exit_code == 2


def test_test_command_on_a_real_template(tmp_path: Path) -> None:
    """Acceptance (P1-NG-05): init + validate + test pass with no edits, for both templates."""
    for template in ("basic", "helpdesk"):
        project = tmp_path / template
        runner = CliRunner()
        assert (
            runner.invoke(
                cli, ["init", f"my-{template}", "--template", template, "--dir", str(project)]
            ).exit_code
            == 0
        )
        assert runner.invoke(cli, ["validate", str(project)]).exit_code == 0
        result = runner.invoke(cli, ["test", str(project)])
        assert result.exit_code == 0, result.output
        assert "PASS default" in result.output


def test_test_command_reports_project_errors(tmp_path: Path) -> None:
    result = CliRunner().invoke(cli, ["test", str(tmp_path)])
    assert result.exit_code == 1 and "agent.yaml" in result.output
