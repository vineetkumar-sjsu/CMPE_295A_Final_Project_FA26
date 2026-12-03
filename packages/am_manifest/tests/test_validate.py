"""P1-NG-01: `am_manifest` (docs/plan/07 §1). One test per rule code of 07 §1.3."""

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import yaml
from am_manifest import (
    Manifest,
    ManifestError,
    derive_capabilities,
    manifest_json_schema,
    parse_manifest,
    tool_phases,
    validate_manifest,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

ROOT = Path(__file__).resolve().parents[3]

CATALOG: dict[str, Any] = {
    "version": 1,
    "tools": [
        {"name": "helpdesk.list_tickets", "phase": 1},
        {"name": "helpdesk.get_ticket", "phase": 1},
        {"name": "helpdesk.reply_ticket", "phase": 1},
        {"name": "helpdesk.escalate_ticket", "phase": 1},
        {"name": "stripe.create_refund", "phase": 2},
        {"name": "stripe.finalize_invoice", "phase": 3},
    ],
}

BASE = """
schema_version: 1
slug: support-triage
name: Support Triage
version: 0.1.0
summary: Drafts replies to open helpdesk tickets and posts them after your approval.
description: Reads open tickets and drafts replies.
category: support
entrypoint_module: support_triage
modes: [ready_to_use, configurable]
triggers: [manual]
permissions:
  llm_profiles: [fast]
  tools: [helpdesk.list_tickets, helpdesk.get_ticket, helpdesk.reply_ticket]
  input: true
configuration_schema:
  type: object
  additionalProperties: false
  required: [max_tickets]
  properties:
    max_tickets: {type: integer, minimum: 1, maximum: 50, default: 10}
    tone: {type: string, enum: [friendly, formal], default: friendly}
ready_to_use:
  defaults: {max_tickets: 5}
"""
FILES = {"agent.yaml", "pyproject.toml", "src/support_triage/__main__.py"}


def base() -> dict[str, Any]:
    return parse_manifest(BASE)


def codes(raw: Any, **kw: Any) -> list[tuple[str, str]]:
    kw.setdefault("bundle_files", FILES)
    with pytest.raises(ManifestError) as exc:
        validate_manifest(raw, CATALOG, **kw)
    return [(e["path"], e["code"]) for e in exc.value.errors]


def test_valid_manifest_is_normalised_with_every_default() -> None:
    m = validate_manifest(base(), CATALOG, bundle_files=FILES)
    assert isinstance(m, Manifest)
    assert m.triggers == ["manual"]
    assert m.sandbox_dataset == "default"
    assert (m.input_schema, m.result_schema, m.default_policy) == (None, None, None)
    assert m.resources.model_dump() == {
        "cpu": 0.5,
        "memory_mb": 512,
        "active_timeout_s": 600,
        "max_input_wait_s": 86400,
    }
    assert m.pricing.model_dump() == {"model": "free", "price_cents": 0}
    assert (m.estimated_minutes_saved_per_run, m.internal) == (5, False)
    assert (m.permissions.knowledge, m.permissions.start_agents) == (False, [])


def test_minimal_manifest_defaults_permissions_and_triggers() -> None:
    raw = base()
    for key in ("permissions", "triggers", "ready_to_use"):
        raw.pop(key)
    raw["modes"] = ["configurable"]
    m = validate_manifest(raw, CATALOG)
    assert m.permissions.model_dump() == {
        "llm_profiles": [],
        "tools": [],
        "input": False,
        "knowledge": False,
        "start_agents": [],
    }
    assert m.triggers == ["manual"]
    dumped = m.model_dump(mode="json")
    assert dumped["ready_to_use"] is None and dumped["configuration_schema"]["type"] == "object"


def test_derive_capabilities_sorted_and_unique() -> None:
    raw = base()
    raw["permissions"] = {
        "llm_profiles": ["smart", "fast"],
        "tools": ["helpdesk.reply_ticket", "helpdesk.list_tickets"],
        "input": True,
        "knowledge": True,
        "start_agents": ["zeta-agent", "alpha-agent"],
    }
    caps = derive_capabilities(validate_manifest(raw, CATALOG, platform_phase=2))
    assert caps == sorted(set(caps))
    assert caps == [
        "agents:start:alpha-agent",
        "agents:start:zeta-agent",
        "input:ask",
        "knowledge:search",
        "llm:fast",
        "llm:smart",
        "tool:helpdesk.list_tickets",
        "tool:helpdesk.reply_ticket",
    ]


# --- one test per rule code (07 §1.3) ---------------------------------------


@pytest.mark.parametrize("text", ["a: [unclosed", "- just\n- a list\n", "plain string", ""])
def test_manifest_yaml(text: str) -> None:
    with pytest.raises(ManifestError) as exc:
        parse_manifest(text)
    assert [e["code"] for e in exc.value.errors] == ["MANIFEST_YAML"]


def test_manifest_yaml_for_non_mapping_input() -> None:
    assert codes(["not", "a", "dict"]) == [("", "MANIFEST_YAML")]


def test_manifest_schema_reports_every_problem_with_pointers() -> None:
    raw = base()
    raw["slug"] = "Bad Slug"
    raw.pop("summary")
    raw["bogus"] = 1
    raw["resources"] = {"cpu": 9}
    found = codes(raw)
    assert ("/slug", "MANIFEST_SCHEMA") in found
    assert ("/summary", "MANIFEST_SCHEMA") in found
    assert ("/bogus", "MANIFEST_SCHEMA") in found
    assert ("/resources/cpu", "MANIFEST_SCHEMA") in found


@pytest.mark.parametrize("value", [2, 0, "1", True, None])
def test_unsupported_schema_version(value: Any) -> None:
    raw = base()
    raw["schema_version"] = value
    assert codes(raw) == [("/schema_version", "UNSUPPORTED_SCHEMA_VERSION")]


def test_unknown_tool() -> None:
    raw = base()
    raw["permissions"]["tools"] = ["helpdesk.list_tickets", "helpdesk.delete_everything"]
    assert codes(raw) == [("/permissions/tools/1", "UNKNOWN_TOOL")]


def test_tool_not_available_depends_on_platform_phase(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = base()
    raw["permissions"]["tools"] = ["stripe.create_refund", "stripe.finalize_invoice"]
    assert codes(raw, platform_phase=1) == [
        ("/permissions/tools/0", "TOOL_NOT_AVAILABLE"),
        ("/permissions/tools/1", "TOOL_NOT_AVAILABLE"),
    ]
    assert codes(raw, platform_phase=2) == [("/permissions/tools/1", "TOOL_NOT_AVAILABLE")]
    validate_manifest(raw, CATALOG, platform_phase=3)
    monkeypatch.setenv("AM_PLATFORM_PHASE", "3")
    validate_manifest(raw, CATALOG)
    monkeypatch.setenv("AM_PLATFORM_PHASE", "2")
    assert codes(raw) == [("/permissions/tools/1", "TOOL_NOT_AVAILABLE")]


def test_no_catalog_skips_catalog_checks() -> None:
    raw = base()
    raw["permissions"]["tools"] = ["anything.at_all"]
    validate_manifest(raw, None)


def test_unknown_llm_profile() -> None:
    raw = base()
    raw["permissions"]["llm_profiles"] = ["fast", "gpt-9"]
    assert codes(raw) == [("/permissions/llm_profiles/1", "UNKNOWN_LLM_PROFILE")]


def test_mode_section_mismatch_both_ways() -> None:
    raw = base()
    raw["modes"] = ["configurable"]
    assert codes(raw) == [("/ready_to_use", "MODE_SECTION_MISMATCH")]
    raw = base()
    raw.pop("ready_to_use")
    assert codes(raw) == [("/ready_to_use", "MODE_SECTION_MISMATCH")]


def test_ready_defaults_invalid_after_schema_defaults() -> None:
    raw = base()
    raw["ready_to_use"]["defaults"] = {"max_tickets": 500}
    assert codes(raw) == [("/ready_to_use/defaults/max_tickets", "READY_DEFAULTS_INVALID")]
    raw["ready_to_use"]["defaults"] = {"tone": "formal"}  # max_tickets comes from its default
    validate_manifest(raw, CATALOG, bundle_files=FILES)
    raw["ready_to_use"]["defaults"] = {"unknown": 1}
    assert codes(raw) == [("/ready_to_use/defaults", "READY_DEFAULTS_INVALID")]


@pytest.mark.parametrize(
    ("change", "path"),
    [
        ({"type": "objekt"}, "/configuration_schema"),
        ({"type": "array"}, "/configuration_schema/type"),
        ({"additionalProperties": True}, "/configuration_schema/additionalProperties"),
    ],
)
def test_config_schema_invalid(change: dict[str, Any], path: str) -> None:
    raw = base()
    raw["configuration_schema"].update(change)
    found = codes(raw)
    assert (path, "CONFIG_SCHEMA_INVALID") in found
    assert {c for _, c in found} == {"CONFIG_SCHEMA_INVALID"}  # defaults not checked then


def test_config_schema_without_additional_properties() -> None:
    raw = base()
    del raw["configuration_schema"]["additionalProperties"]
    assert codes(raw) == [("/configuration_schema/additionalProperties", "CONFIG_SCHEMA_INVALID")]


@pytest.mark.parametrize(
    "name", ["password", "client_secret", "apiKey", "api_key", "PRIVATE_KEY", "credentials"]
)
def test_secret_in_configuration_by_name_at_any_depth(name: str) -> None:
    raw = base()
    raw["configuration_schema"]["properties"]["auth"] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {name: {"type": "string"}},
    }
    raw["ready_to_use"]["defaults"] = {"max_tickets": 5}
    assert codes(raw) == [
        (f"/configuration_schema/properties/auth/properties/{name}", "SECRET_IN_CONFIGURATION")
    ]


def test_secret_in_configuration_by_password_format() -> None:
    raw = base()
    raw["configuration_schema"]["properties"]["pin"] = {"type": "string", "format": "password"}
    assert codes(raw) == [("/configuration_schema/properties/pin", "SECRET_IN_CONFIGURATION")]


def test_entrypoint_missing_only_when_files_given() -> None:
    assert codes(base(), bundle_files={"agent.yaml", "src/other/__main__.py"}) == [
        ("/entrypoint_module", "ENTRYPOINT_MISSING")
    ]
    validate_manifest(base(), CATALOG)  # bundle_files=None skips the check


@pytest.mark.parametrize("key", ["input_schema", "result_schema"])
def test_schema_invalid(key: str) -> None:
    raw = base()
    raw[key] = {"type": "nonsense"}
    assert codes(raw) == [(f"/{key}", "SCHEMA_INVALID")]


def test_policy_invalid_schema_and_unknown_tools() -> None:
    raw = base()
    raw["default_policy"] = {"timezone": "Not/AZone"}
    assert codes(raw) == [("/default_policy/timezone", "POLICY_INVALID")]
    raw["default_policy"] = {
        "approval_rules": [{"tool": "stripe.create_refund", "always": True}],
        "blocked_tools": ["helpdesk.escalate_ticket"],
    }
    assert codes(raw) == [
        ("/default_policy/approval_rules/0/tool", "POLICY_INVALID"),
        ("/default_policy/blocked_tools/0", "POLICY_INVALID"),
    ]
    raw["default_policy"] = {
        "approval_rules": [{"tool": "helpdesk.reply_ticket", "always": True}],
        "spend_cap_cents_per_day": 5000,
    }
    m = validate_manifest(raw, CATALOG, bundle_files=FILES)
    assert m.default_policy == raw["default_policy"]


def test_trigger_invalid() -> None:
    raw = base()
    raw["triggers"] = ["manual", "agent"]
    assert codes(raw) == [("/triggers", "TRIGGER_INVALID")]
    raw["input_schema"] = {"type": "object"}
    validate_manifest(raw, CATALOG, bundle_files=FILES)


def test_unknown_agent_only_when_known_agents_given() -> None:
    raw = base()
    raw["permissions"]["start_agents"] = ["invoicing-tax", "ghost-agent"]
    assert codes(raw, known_agents={"invoicing-tax"}) == [
        ("/permissions/start_agents/1", "UNKNOWN_AGENT")
    ]
    validate_manifest(raw, CATALOG, bundle_files=FILES)


@pytest.mark.parametrize(
    ("model", "price", "ok"),
    [
        ("free", 0, True),
        ("free", 1, False),
        ("per_run", 0, False),
        ("per_run", 1, True),
        ("per_run", 10000, True),
        ("per_run", 10001, False),
        ("monthly", 99, False),
        ("monthly", 100, True),
        ("monthly", 100000, True),
        ("monthly", 100001, False),
    ],
)
def test_pricing_invalid(model: str, price: int, ok: bool) -> None:
    raw = base()
    raw["pricing"] = {"model": model, "price_cents": price}
    if ok:
        validate_manifest(raw, CATALOG, bundle_files=FILES)
    else:
        assert codes(raw) == [("/pricing/price_cents", "PRICING_INVALID")]


def test_all_errors_returned_sorted_by_path() -> None:
    raw = base()
    raw["permissions"]["tools"] = ["nope.tool"]
    raw["permissions"]["llm_profiles"] = ["nope"]
    raw["pricing"] = {"model": "free", "price_cents": 5}
    raw["triggers"] = ["agent"]
    found = codes(raw)
    assert [p for p, _ in found] == sorted(p for p, _ in found)
    assert {c for _, c in found} == {
        "UNKNOWN_TOOL",
        "UNKNOWN_LLM_PROFILE",
        "PRICING_INVALID",
        "TRIGGER_INVALID",
    }


def test_errors_are_capped_at_50() -> None:
    raw = base()
    raw["permissions"]["tools"] = [f"x.t{i}" for i in range(80)]
    with pytest.raises(ManifestError) as exc:
        validate_manifest(raw, CATALOG)
    assert len(exc.value.errors) == 50


# --- catalog shapes ----------------------------------------------------------


@dataclass
class _Tool:
    name: str
    phase: int = 1


@dataclass
class _Catalog:
    tools: list[_Tool] = field(default_factory=list)


def test_tool_phases_accepts_models_dicts_and_mappings() -> None:
    assert tool_phases(None) is None
    assert tool_phases({}) is None
    assert tool_phases(CATALOG)["stripe.create_refund"] == 2  # type: ignore[index]
    assert tool_phases(_Catalog([_Tool("a.b", 3)])) == {"a.b": 3}
    assert tool_phases({"tools": {"a.b": {"name": "a.b"}}}) == {"a.b": 1}


def test_real_catalog_file_when_present() -> None:
    path = ROOT / "contracts" / "tools" / "tool-catalog.yaml"
    if not path.exists():
        pytest.skip("contracts/tools/tool-catalog.yaml (SP, P1-SP-00) not in the repository yet")
    catalog = yaml.safe_load(path.read_text())
    validate_manifest(base(), catalog, bundle_files=FILES)


# --- the packaged JSON Schema --------------------------------------------------


def test_packaged_schema_matches_contract_file() -> None:
    import json

    contract = json.loads((ROOT / "contracts/schemas/agent-manifest.schema.json").read_text())
    assert manifest_json_schema() == contract


# --- fuzzing -------------------------------------------------------------------

_scalars = st.one_of(
    st.none(), st.booleans(), st.integers(), st.floats(allow_nan=True), st.text(max_size=20)
)
_json = st.recursive(
    _scalars,
    lambda inner: (
        st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=12), inner, max_size=4)
    ),
    max_leaves=20,
)
_keys = st.sampled_from(
    [
        "schema_version",
        "slug",
        "modes",
        "permissions",
        "configuration_schema",
        "ready_to_use",
        "triggers",
        "input_schema",
        "default_policy",
        "pricing",
        "resources",
        "entrypoint_module",
    ]
)


def _check(raw: Any) -> None:
    try:
        validate_manifest(raw, CATALOG, bundle_files=FILES, known_agents=set())
    except ManifestError as exc:
        assert exc.errors
        for e in exc.errors:
            assert set(e) == {"path", "code", "message"}
            assert isinstance(e["path"], str) and isinstance(e["message"], str)


@settings(max_examples=300, suppress_health_check=[HealthCheck.too_slow], deadline=None)
@given(st.dictionaries(_keys, _json, max_size=8))
def test_fuzz_random_values_on_real_keys(overrides: dict[str, Any]) -> None:
    raw = base()
    raw.update(overrides)
    _check(raw)


@settings(max_examples=200, deadline=None)
@given(_json)
def test_fuzz_random_documents(doc: Any) -> None:
    _check(doc)


@settings(max_examples=200, deadline=None)
@given(st.text(max_size=200))
def test_fuzz_random_yaml_text(text: str) -> None:
    try:
        raw = parse_manifest(text)
    except ManifestError as exc:
        assert exc.errors[0]["code"] == "MANIFEST_YAML"
        return
    _check(copy.deepcopy(raw))
