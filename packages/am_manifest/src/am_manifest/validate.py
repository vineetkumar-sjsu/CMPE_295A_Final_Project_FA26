"""Manifest parsing, validation and capability derivation (contract I-13, docs/plan/07 §1.2-1.3)."""

import json
import os
import re
from collections.abc import Mapping
from functools import cache
from importlib import resources
from typing import Any

import yaml
from am_contracts.policy import Policy
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from am_manifest.errors import ManifestError, error
from am_manifest.models import Manifest
from am_manifest.schema_utils import apply_schema_defaults, is_valid_schema, pointer

LLM_PROFILES = frozenset({"fast", "smart", "local", "mock"})
SECRET_NAME = re.compile(r"(?i)(password|secret|token|api_?key|private_?key|credential)")
PRICE_RANGES = {"free": (0, 0), "per_run": (1, 10000), "monthly": (100, 100000)}
DEFAULT_PLATFORM_PHASE = 1


@cache
def manifest_json_schema() -> dict[str, Any]:
    """The JSON Schema of `agent.yaml` (a copy of contracts/schemas/agent-manifest.schema.json)."""
    text = resources.files("am_manifest").joinpath("agent-manifest.schema.json").read_text()
    data: dict[str, Any] = json.loads(text)
    return data


@cache
def _validator() -> Draft202012Validator:
    return Draft202012Validator(manifest_json_schema())


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def parse_manifest(text: str) -> dict[str, Any]:
    """YAML `safe_load` of `agent.yaml`. Raises `ManifestError` (`MANIFEST_YAML`)."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ManifestError([error("", "MANIFEST_YAML", f"invalid YAML: {exc}")]) from exc
    if not isinstance(data, dict):
        raise ManifestError([error("", "MANIFEST_YAML", "the manifest must be a YAML mapping")])
    return data


# ---------------------------------------------------------------------------
# Catalog access (duck-typed until am_contracts.tools.ToolCatalog exists)
# ---------------------------------------------------------------------------


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def tool_phases(catalog: Any) -> dict[str, int] | None:
    """`{tool name: phase}` from a `ToolCatalog`, the parsed catalog YAML, or None.

    Accepts anything with a `tools` attribute or key holding a list of descriptors (or a
    `{name: descriptor}` mapping). Returns None when there is no catalog, in which case
    the `UNKNOWN_TOOL` and `TOOL_NOT_AVAILABLE` checks are skipped.
    """
    if catalog is None:
        return None
    tools = _get(catalog, "tools", None)
    if tools is None:
        return None
    items = tools.values() if isinstance(tools, Mapping) else tools
    phases: dict[str, int] = {}
    for t in items:
        name = _get(t, "name")
        if isinstance(name, str):
            phase = _get(t, "phase", 1)
            phases[name] = phase if isinstance(phase, int) else 1
    return phases


def _platform_phase(explicit: int | None) -> int:
    if explicit is not None:
        return explicit
    try:
        return int(os.environ.get("AM_PLATFORM_PHASE", DEFAULT_PLATFORM_PHASE))
    except ValueError:
        return DEFAULT_PLATFORM_PHASE


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _schema_errors(raw: dict[str, Any]) -> list[dict[str, Any]]:
    errors = []
    for e in _validator().iter_errors(raw):
        parts = list(e.absolute_path)
        if parts == ["schema_version"]:
            continue  # reported as UNSUPPORTED_SCHEMA_VERSION
        if e.validator == "required" and isinstance(e.instance, dict):
            missing = [k for k in e.validator_value if k not in e.instance]
            for key in missing:
                errors.append(
                    error(pointer([*parts, key]), "MANIFEST_SCHEMA", f"'{key}' is required")
                )
            continue
        if e.validator == "additionalProperties" and isinstance(e.instance, dict):
            allowed = set((e.schema.get("properties") or {}).keys())
            for key in [k for k in e.instance if k not in allowed]:
                errors.append(
                    error(pointer([*parts, key]), "MANIFEST_SCHEMA", f"unknown key '{key}'")
                )
            continue
        errors.append(error(pointer(parts), "MANIFEST_SCHEMA", e.message))
    return errors


def _str_list(value: Any) -> list[tuple[int, str]]:
    if not isinstance(value, list):
        return []
    return [(i, v) for i, v in enumerate(value) if isinstance(v, str)]


def _secret_properties(schema: Any, path: list[Any]) -> list[dict[str, Any]]:
    """Properties (at any depth) whose name looks secret or that use `format: password`."""
    found: list[dict[str, Any]] = []
    if isinstance(schema, dict):
        if schema.get("format") == "password":
            found.append(
                error(
                    pointer(path),
                    "SECRET_IN_CONFIGURATION",
                    "configuration must not hold secrets (format: password); use a connection",
                )
            )
        for key, sub in schema.items():
            if key == "properties" and isinstance(sub, dict):
                for name, prop in sub.items():
                    if SECRET_NAME.search(str(name)):
                        found.append(
                            error(
                                pointer([*path, "properties", name]),
                                "SECRET_IN_CONFIGURATION",
                                f"property '{name}' looks like a secret; "
                                "credentials belong in a connection, not in configuration",
                            )
                        )
                    found.extend(_secret_properties(prop, [*path, "properties", name]))
            elif isinstance(sub, dict | list):
                found.extend(_secret_properties(sub, [*path, key]))
    elif isinstance(schema, list):
        for i, sub in enumerate(schema):
            found.extend(_secret_properties(sub, [*path, i]))
    return found


def _check_configuration(raw: dict[str, Any], modes: list[str]) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    cfg = raw.get("configuration_schema")
    if not isinstance(cfg, dict):
        return errors  # missing/wrong type is a MANIFEST_SCHEMA error
    problem = is_valid_schema(cfg)
    if problem is not None:
        errors.append(error("/configuration_schema", "CONFIG_SCHEMA_INVALID", problem))
    if cfg.get("type") != "object":
        errors.append(
            error("/configuration_schema/type", "CONFIG_SCHEMA_INVALID", "type must be 'object'")
        )
    if cfg.get("additionalProperties") is not False:
        errors.append(
            error(
                "/configuration_schema/additionalProperties",
                "CONFIG_SCHEMA_INVALID",
                "additionalProperties must be false",
            )
        )
    errors.extend(_secret_properties(cfg, ["configuration_schema"]))
    config_ok = not any(e["code"] == "CONFIG_SCHEMA_INVALID" for e in errors)

    section = raw.get("ready_to_use")
    has_section = "ready_to_use" in raw and section is not None
    if ("ready_to_use" in modes) != has_section:
        errors.append(
            error(
                "/ready_to_use",
                "MODE_SECTION_MISMATCH",
                "the ready_to_use section is required exactly when 'ready_to_use' is in modes",
            )
        )
    elif has_section and config_ok and isinstance(section, dict):
        defaults = section.get("defaults")
        if isinstance(defaults, dict):
            resolved = apply_schema_defaults(cfg, defaults)
            for e in Draft202012Validator(cfg).iter_errors(resolved):
                errors.append(
                    error(
                        pointer(["ready_to_use", "defaults", *e.absolute_path]),
                        "READY_DEFAULTS_INVALID",
                        e.message,
                    )
                )
    return errors


def _check_policy(raw: dict[str, Any], tools: set[str]) -> list[dict[str, Any]]:
    policy = raw.get("default_policy")
    if not isinstance(policy, dict):
        return []
    try:
        parsed = Policy.model_validate(policy)
    except ValidationError as exc:
        return [
            error(
                pointer(["default_policy", *e["loc"]]),
                "POLICY_INVALID",
                e["msg"],
            )
            for e in exc.errors()
        ]
    errors = []
    for i, rule in enumerate(parsed.approval_rules):
        if rule.tool not in tools:
            errors.append(
                error(
                    f"/default_policy/approval_rules/{i}/tool",
                    "POLICY_INVALID",
                    f"tool '{rule.tool}' is not in permissions.tools",
                )
            )
    for i, tool in enumerate(parsed.blocked_tools):
        if tool not in tools:
            errors.append(
                error(
                    f"/default_policy/blocked_tools/{i}",
                    "POLICY_INVALID",
                    f"tool '{tool}' is not in permissions.tools",
                )
            )
    return errors


def validate_manifest(
    raw: dict[str, Any],
    catalog: Any,
    *,
    bundle_files: set[str] | None = None,
    known_agents: set[str] | None = None,
    platform_phase: int | None = None,
) -> Manifest:
    """Validate a parsed manifest and return it normalised (every default applied).

    - `catalog`: the tool catalog (`am_contracts.tools.ToolCatalog`, or the parsed YAML).
      `None` skips the catalog checks (`UNKNOWN_TOOL`, `TOOL_NOT_AVAILABLE`).
    - `bundle_files`: paths in the bundle; enables `ENTRYPOINT_MISSING`.
    - `known_agents`: published agent slugs; enables `UNKNOWN_AGENT`.
    - `platform_phase`: tools with a higher catalog `phase` are `TOOL_NOT_AVAILABLE`.
      Default: env `AM_PLATFORM_PHASE`, else 1.

    Raises `ManifestError` with every error found (07 §1.3).
    """
    if not isinstance(raw, dict):
        raise ManifestError([error("", "MANIFEST_YAML", "the manifest must be a mapping")])
    errors = _schema_errors(raw)

    version = raw.get("schema_version")
    if version != 1 or isinstance(version, bool):
        errors.append(
            error("/schema_version", "UNSUPPORTED_SCHEMA_VERSION", "schema_version must be 1")
        )

    perms = raw.get("permissions") if isinstance(raw.get("permissions"), dict) else {}
    assert isinstance(perms, dict)

    phases = tool_phases(catalog)
    phase_now = _platform_phase(platform_phase)
    for i, tool in _str_list(perms.get("tools")):
        if phases is None:
            break
        path = f"/permissions/tools/{i}"
        if tool not in phases:
            errors.append(error(path, "UNKNOWN_TOOL", f"'{tool}' is not in the tool catalog"))
        elif phases[tool] > phase_now:
            errors.append(
                error(
                    path,
                    "TOOL_NOT_AVAILABLE",
                    f"'{tool}' is available from phase {phases[tool]} (platform phase {phase_now})",
                )
            )

    for i, profile in _str_list(perms.get("llm_profiles")):
        if profile not in LLM_PROFILES:
            errors.append(
                error(
                    f"/permissions/llm_profiles/{i}",
                    "UNKNOWN_LLM_PROFILE",
                    f"unknown LLM profile '{profile}' (fast, smart, local or mock)",
                )
            )

    modes = [m for _, m in _str_list(raw.get("modes"))]
    errors.extend(_check_configuration(raw, modes))

    entry = raw.get("entrypoint_module")
    if bundle_files is not None and isinstance(entry, str):
        main = f"src/{entry}/__main__.py"
        if main not in bundle_files:
            errors.append(
                error("/entrypoint_module", "ENTRYPOINT_MISSING", f"{main} is not in the bundle")
            )

    for key in ("input_schema", "result_schema"):
        value = raw.get(key)
        if isinstance(value, dict):
            problem = is_valid_schema(value)
            if problem is not None:
                errors.append(error(f"/{key}", "SCHEMA_INVALID", problem))

    errors.extend(_check_policy(raw, {t for _, t in _str_list(perms.get("tools"))}))

    triggers = [t for _, t in _str_list(raw.get("triggers"))]
    if "agent" in triggers and raw.get("input_schema") is None:
        errors.append(
            error("/triggers", "TRIGGER_INVALID", "the 'agent' trigger requires an input_schema")
        )

    if known_agents is not None:
        for i, slug in _str_list(perms.get("start_agents")):
            if slug not in known_agents:
                errors.append(
                    error(
                        f"/permissions/start_agents/{i}",
                        "UNKNOWN_AGENT",
                        f"no published agent '{slug}'",
                    )
                )

    pricing = raw.get("pricing")
    if isinstance(pricing, dict):
        model, price = pricing.get("model"), pricing.get("price_cents")
        if model in PRICE_RANGES and isinstance(price, int) and not isinstance(price, bool):
            low, high = PRICE_RANGES[model]
            if not low <= price <= high:
                errors.append(
                    error(
                        "/pricing/price_cents",
                        "PRICING_INVALID",
                        f"price_cents for '{model}' must be between {low} and {high}",
                    )
                )

    if errors:
        raise ManifestError(errors)
    try:
        return Manifest.model_validate(raw)
    except ValidationError as exc:  # defensive: the JSON Schema should already have caught it
        raise ManifestError(
            [error(pointer(e["loc"]), "MANIFEST_SCHEMA", e["msg"]) for e in exc.errors()]
        ) from exc


def derive_capabilities(m: Manifest) -> list[str]:
    """Capabilities a run of this agent may hold (07 §1.3), sorted and unique."""
    caps = {f"llm:{p}" for p in m.permissions.llm_profiles}
    caps |= {f"tool:{t}" for t in m.permissions.tools}
    if m.permissions.input:
        caps.add("input:ask")
    if m.permissions.knowledge:
        caps.add("knowledge:search")
    caps |= {f"agents:start:{s}" for s in m.permissions.start_agents}
    return sorted(caps)
