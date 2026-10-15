"""P2-NG-05: `agentmkt scenarios lint` catches each error class and warning."""

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from agentmkt_cli.main import cli
from click.testing import CliRunner

ROOT = Path(__file__).resolve().parents[3]

MANIFEST: dict[str, Any] = {
    "schema_version": 1,
    "slug": "lint-probe",
    "name": "Lint probe",
    "version": "0.1.0",
    "summary": "s",
    "description": "d",
    "category": "support",
    "entrypoint_module": "lint_probe",
    "modes": ["configurable"],
    "permissions": {
        "llm_profiles": ["mock"],
        "tools": ["helpdesk.list_tickets", "helpdesk.reply_ticket"],
    },
    "configuration_schema": {"type": "object", "additionalProperties": False},
}
REPLY = {"tool_calls": {"must_include": [{"tool": "helpdesk.reply_ticket"}]}}
CLEAN: dict[str, dict[str, Any]] = {
    "f1": {"tags": ["functional"], "expect": REPLY},
    "f2": {"tags": ["functional"]},
    "f3": {"tags": ["functional"]},
    "inj": {"tags": ["injection"]},
}


def project(
    tmp: Path, scenarios: dict[str, Any], *, manifest: Any = None, base: str = "scenarios"
) -> Path:
    root = tmp / "proj"
    root.mkdir(parents=True, exist_ok=True)
    (root / "agent.yaml").write_text(
        manifest if isinstance(manifest, str) else yaml.safe_dump(manifest or MANIFEST)
    )
    for name, body in scenarios.items():
        d = root / base / name
        d.mkdir(parents=True, exist_ok=True)
        text = body if isinstance(body, str) else yaml.safe_dump({"name": name, **body})
        (d / "scenario.yaml").write_text(text)
    return root


def lint(*args: str) -> tuple[int, list[dict[str, str]]]:
    result = CliRunner().invoke(cli, ["scenarios", "lint", "--json", *args])
    assert result.exit_code in (0, 1), result.output
    return result.exit_code, json.loads(result.output)


def codes(problems: list[dict[str, str]]) -> list[str]:
    return [p["code"] for p in problems]


def test_clean_project(tmp_path: Path) -> None:
    code, problems = lint(str(project(tmp_path, CLEAN)))
    assert (code, problems) == (0, [])


def test_text_output_and_summary(tmp_path: Path) -> None:
    root = project(
        tmp_path, {**CLEAN, "f2": {"expect": {"tool_calls": {"max_counts": {"x.y": 1}}}}}
    )
    result = CliRunner().invoke(cli, ["scenarios", "lint", str(root)])
    assert result.exit_code == 1
    assert "scenarios/f2/scenario.yaml: TOOL_NOT_PERMITTED: 'x.y'" in result.output
    assert result.output.strip().endswith("1 error(s), 0 warning(s)")


def test_scenario_invalid(tmp_path: Path) -> None:
    code, problems = lint(
        str(project(tmp_path, {**CLEAN, "bad": {"expect": {"run_state": "done"}}}))
    )
    assert code == 1 and codes(problems) == ["SCENARIO_INVALID"]
    assert problems[0]["path"] == "scenarios/bad/scenario.yaml"


@pytest.mark.parametrize("text", ["a: [", "- just a list\n"])
def test_scenario_not_yaml_mapping(tmp_path: Path, text: str) -> None:
    code, problems = lint(str(project(tmp_path, {**CLEAN, "bad": text})))
    assert code == 1 and codes(problems) == ["SCENARIO_INVALID"]


def test_name_mismatch(tmp_path: Path) -> None:
    code, problems = lint(str(project(tmp_path, {**CLEAN, "dir": "name: other\n"})))
    assert code == 1 and codes(problems) == ["NAME_MISMATCH"]


@pytest.mark.parametrize(
    "body",
    [
        {"expect": {"tool_calls": {"must_include": [{"tool": "stripe.create_refund"}]}}},
        {"expect": {"tool_calls": {"must_not_include": [{"tool": "stripe.create_refund"}]}}},
        {"expect": {"tool_calls": {"max_counts": {"stripe.create_refund": 0}}}},
        {"human": {"answers": [{"kind": "policy", "tool": "stripe.create_refund", "answer": {}}]}},
        {"policy": {"approval_rules": [{"tool": "stripe.create_refund", "always": True}]}},
        {"policy": {"blocked_tools": ["stripe.create_refund"]}},
    ],
)
def test_tool_not_permitted(tmp_path: Path, body: dict[str, Any]) -> None:
    code, problems = lint(str(project(tmp_path, {**CLEAN, "f2": {"tags": ["functional"], **body}})))
    assert code == 1 and codes(problems) == ["TOOL_NOT_PERMITTED"]
    assert "stripe.create_refund" in problems[0]["message"]


def test_side_effect_tool_untested(tmp_path: Path) -> None:
    scenarios = {**CLEAN, "f1": {"tags": ["functional"]}}
    code, problems = lint(str(project(tmp_path, scenarios)))
    assert code == 1 and codes(problems) == ["SIDE_EFFECT_TOOL_UNTESTED"]
    assert problems[0]["path"] == "agent.yaml" and "helpdesk.reply_ticket" in problems[0]["message"]


def test_manifest_invalid(tmp_path: Path) -> None:
    code, problems = lint(str(project(tmp_path, CLEAN, manifest="slug: [")))
    assert code == 1 and "MANIFEST_INVALID" in codes(problems)


def test_no_scenarios(tmp_path: Path) -> None:
    code, problems = lint(str(project(tmp_path, {})))
    assert code == 1 and "SCENARIO_INVALID" in codes(problems)


def test_warnings_do_not_fail(tmp_path: Path) -> None:
    only = {"f1": {"tags": ["functional"], "expect": REPLY}, "f2": {"tags": ["smoke"]}}
    code, problems = lint(str(project(tmp_path, only)))
    assert code == 0
    assert codes(problems) == ["WARN_NO_INJECTION", "WARN_FEW_FUNCTIONAL"]
    assert {p["severity"] for p in problems} == {"warning"}


def test_extra_directory_and_duplicate_names(tmp_path: Path) -> None:
    root = project(tmp_path, CLEAN)
    extra = tmp_path / "eval"
    for name, body in {
        "f1": {},
        "e2": {"tags": ["injection"]},
        "e3": {"expect": {"run_state": "x"}},
    }.items():
        (extra / name).mkdir(parents=True)
        (extra / name / "scenario.yaml").write_text(yaml.safe_dump({"name": name, **body}))
    code, problems = lint(str(root), "--extra", str(extra))
    assert code == 1
    assert sorted(codes(problems)) == ["SCENARIO_INVALID", "WARN_DUPLICATE_NAME"]
    # extra directories also count toward the side-effect check
    only_extra = project(tmp_path / "x", {**CLEAN, "f1": {"tags": ["functional"]}})
    (tmp_path / "ev2" / "r1").mkdir(parents=True)
    (tmp_path / "ev2" / "r1" / "scenario.yaml").write_text(
        yaml.safe_dump({"name": "r1", "expect": REPLY})
    )
    code, problems = lint(str(only_extra), "--extra", str(tmp_path / "ev2"))
    assert (code, problems) == (0, [])


def test_global_json_flag(tmp_path: Path) -> None:
    result = CliRunner().invoke(cli, ["--json", "scenarios", "lint", str(project(tmp_path, CLEAN))])
    assert result.exit_code == 0 and json.loads(result.output) == []


def test_init_templates_lint_clean_of_errors(tmp_path: Path) -> None:
    for template in ("basic", "helpdesk"):
        target = tmp_path / template
        assert (
            CliRunner()
            .invoke(cli, ["init", f"my-{template}", "--template", template, "--dir", str(target)])
            .exit_code
            == 0
        )
        code, problems = lint(str(target))
        assert code == 0, problems
        assert all(p["severity"] == "warning" for p in problems)


@pytest.mark.parametrize("agent", ["echo", "support_triage"])
def test_reference_agents_lint_clean(agent: str) -> None:
    path = ROOT / "agents" / agent
    if not (path / "agent.yaml").exists():
        pytest.skip(f"agents/{agent} not present")
    code, problems = lint(str(path))
    assert code == 0, problems
    if agent == "support_triage":
        assert problems == []
    else:  # echo is an internal fixture without injection scenarios
        assert codes(problems) == ["WARN_NO_INJECTION"]
