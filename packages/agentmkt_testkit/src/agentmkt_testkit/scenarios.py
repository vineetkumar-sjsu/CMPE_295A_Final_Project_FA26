"""Scenario files: `scenarios/<name>/scenario.yaml` (docs/plan/07 §6.1)."""

from pathlib import Path

import yaml
from am_contracts.scenario import Scenario
from pydantic import ValidationError


class ScenarioError(Exception):
    """A scenario file is missing, not YAML, or does not match the scenario schema."""


def load_scenario(path: Path | str) -> Scenario:
    """Load one scenario from its `scenario.yaml` (or the directory holding it).

    The scenario's `name` must equal its directory name.
    """
    p = Path(path)
    file = p / "scenario.yaml" if p.is_dir() else p
    if not file.is_file():
        raise ScenarioError(f"{file}: not found")
    try:
        raw = yaml.safe_load(file.read_text())
    except yaml.YAMLError as exc:
        raise ScenarioError(f"{file}: invalid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ScenarioError(f"{file}: a scenario must be a YAML mapping")
    try:
        scenario = Scenario.model_validate(raw)
    except ValidationError as exc:
        raise ScenarioError(f"{file}: {exc}") from exc
    if scenario.name != file.parent.name:
        raise ScenarioError(
            f"{file}: name '{scenario.name}' must equal its directory name '{file.parent.name}'"
        )
    return scenario


def list_scenarios(project_dir: Path | str) -> list[Path]:
    """Directories under `<project>/scenarios/` that contain a `scenario.yaml`, sorted."""
    root = Path(project_dir) / "scenarios"
    if not root.is_dir():
        return []
    return sorted(d for d in root.iterdir() if (d / "scenario.yaml").is_file())


__all__ = ["ScenarioError", "list_scenarios", "load_scenario"]
