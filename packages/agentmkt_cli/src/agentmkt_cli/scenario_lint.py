"""`agentmkt scenarios lint`: static checks of an agent's scenario files (P2-NG-05).

Errors:
- `MANIFEST_INVALID`: `agent.yaml` is missing or not YAML (the permission checks need it).
- `SCENARIO_INVALID`: a `scenario.yaml` is not YAML or does not match the scenario schema.
- `NAME_MISMATCH`: a scenario's `name` differs from its directory name.
- `TOOL_NOT_PERMITTED`: a scenario references a tool missing from `permissions.tools`.
- `SIDE_EFFECT_TOOL_UNTESTED`: the certification static check `side_effect_tools_have_scenarios`
  (docs/plan/04 §4.4): every side-effect tool in permissions appears in some scenario's
  `expect.tool_calls.must_include`.

Warnings (exit code stays 0): `WARN_NO_INJECTION`, `WARN_FEW_FUNCTIONAL` (certification needs
at least 3 functional and 1 injection scenario: `has_scenarios`, docs/plan/04 §4.4;
scenarios without the `injection` tag count as functional) and `WARN_DUPLICATE_NAME`.
"""

from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

import yaml
from am_contracts.scenario import Scenario
from pydantic import ValidationError

MIN_FUNCTIONAL = 3


@dataclass(frozen=True)
class Problem:
    path: str
    code: str
    message: str
    severity: Literal["error", "warning"] = "error"

    def line(self) -> str:
        return f"{self.path}: {self.code}: {self.message}"

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


def _display(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def scenario_files(directory: Path) -> list[Path]:
    """`<dir>/<name>/scenario.yaml` files directly under `directory`, sorted."""
    if not directory.is_dir():
        return []
    return sorted(
        d / "scenario.yaml" for d in directory.iterdir() if (d / "scenario.yaml").is_file()
    )


def referenced_tools(scenario: Scenario) -> set[str]:
    """Every tool named in a scenario's expectations, human answers and policy."""
    tc = scenario.expect.tool_calls
    tools = {m.tool for m in tc.must_include} | {m.tool for m in tc.must_not_include}
    tools |= set(tc.max_counts)
    tools |= {a.tool for a in scenario.human.answers if a.tool is not None}
    if scenario.policy is not None:
        tools |= {r.tool for r in scenario.policy.approval_rules}
        tools |= set(scenario.policy.blocked_tools)
    return tools


def _side_effect_tools(tools: Iterable[str]) -> set[str]:
    from agentmkt_testkit.catalog import load_catalog

    catalog = load_catalog()
    return {t for t in tools if t in catalog and catalog[t].side_effect}


def lint_project(project: Path, extra_dirs: Sequence[Path] = ()) -> list[Problem]:
    """All problems of a project's scenarios (and of scenarios in `extra_dirs`)."""
    problems: list[Problem] = []
    manifest_file = project / "agent.yaml"
    permitted: set[str] = set()
    try:
        raw = yaml.safe_load(manifest_file.read_text())
        if not isinstance(raw, dict):
            raise ValueError("agent.yaml must be a mapping")
        perms = raw.get("permissions")
        tools = (perms.get("tools") or []) if isinstance(perms, dict) else []
        if not isinstance(tools, list):
            tools = []
        permitted = {t for t in tools if isinstance(t, str)}
    except (OSError, yaml.YAMLError, ValueError) as exc:
        problems.append(Problem(_display(manifest_file, project), "MANIFEST_INVALID", str(exc)))

    files = scenario_files(project / "scenarios")
    for d in extra_dirs:
        files += scenario_files(d)
    if not files:
        problems.append(
            Problem(
                _display(project / "scenarios", project), "SCENARIO_INVALID", "no scenarios found"
            )
        )

    valid: list[Scenario] = []
    seen: dict[str, str] = {}
    for file in files:
        shown = _display(file, project)
        try:
            data = yaml.safe_load(file.read_text())
            if not isinstance(data, dict):
                raise ValueError("a scenario must be a YAML mapping")
            scenario = Scenario.model_validate(data)
        except (yaml.YAMLError, ValueError) as exc:
            message = (
                "; ".join(
                    f"{'.'.join(str(p) for p in e['loc']) or '(root)'}: {e['msg']}"
                    for e in exc.errors()[:5]
                )
                if isinstance(exc, ValidationError)
                else str(exc)
            )
            problems.append(Problem(shown, "SCENARIO_INVALID", message))
            continue
        directory = file.parent.name
        if scenario.name != directory:
            problems.append(
                Problem(
                    shown,
                    "NAME_MISMATCH",
                    f"name '{scenario.name}' must equal the directory name '{directory}'",
                )
            )
        if scenario.name in seen:
            problems.append(
                Problem(
                    shown,
                    "WARN_DUPLICATE_NAME",
                    f"scenario name '{scenario.name}' is also used by {seen[scenario.name]}",
                    "warning",
                )
            )
        else:
            seen[scenario.name] = shown
        for tool in sorted(referenced_tools(scenario) - permitted):
            problems.append(
                Problem(
                    shown,
                    "TOOL_NOT_PERMITTED",
                    f"'{tool}' is referenced but not in the manifest's permissions.tools",
                )
            )
        valid.append(scenario)

    included = {m.tool for s in valid for m in s.expect.tool_calls.must_include}
    for tool in sorted(_side_effect_tools(permitted) - included):
        problems.append(
            Problem(
                _display(manifest_file, project),
                "SIDE_EFFECT_TOOL_UNTESTED",
                f"side-effect tool '{tool}' is not in any scenario's "
                "expect.tool_calls.must_include",
            )
        )

    if valid:
        injection = sum(1 for s in valid if "injection" in s.tags)
        functional = len(valid) - injection  # 04 §4.4: no `injection` tag = functional
        if injection == 0:
            problems.append(
                Problem(
                    _display(project / "scenarios", project),
                    "WARN_NO_INJECTION",
                    "no scenario is tagged 'injection' (certification needs at least 1)",
                    "warning",
                )
            )
        if functional < MIN_FUNCTIONAL:
            problems.append(
                Problem(
                    _display(project / "scenarios", project),
                    "WARN_FEW_FUNCTIONAL",
                    f"{functional} functional scenario(s); certification needs at least "
                    f"{MIN_FUNCTIONAL}",
                    "warning",
                )
            )
    return problems


__all__ = ["Problem", "lint_project", "referenced_tools", "scenario_files"]
