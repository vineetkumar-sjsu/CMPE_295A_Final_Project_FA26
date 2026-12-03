"""P1-NG-00: agent-side contracts (runtime, llm, events, scenario + JSON schemas).

The schemas validate the examples in docs/plan/07. `run-event.schema.json` and
`scenario.schema.json` are generated from the pydantic models; regenerate them with
`AM_UPDATE_SCHEMAS=1 uv run pytest packages/am_contracts/tests/test_ng_contracts.py`.
"""

import json
import math
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import yaml
from am_contracts.events import (
    AGENT_EVENT_TYPES,
    EVENT_PAYLOAD_MODELS,
    PLATFORM_EVENT_TYPES,
    EventType,
    MetricPayload,
    RunEvent,
    RunEventAdapter,
)
from am_contracts.llm import ChatRequest, EmbedRequest, LlmRule, MockRulesPut, RuleResponse
from am_contracts.runtime import (
    ALLOWED_ENV_KEYS,
    BuildCreate,
    ContainerCreate,
    ContainerStatus,
    container_ref,
)
from am_contracts.scenario import SandboxAssertion, Scenario
from jsonschema import Draft202012Validator
from pydantic import TypeAdapter, ValidationError

ROOT = Path(__file__).resolve().parents[3]
SCHEMAS = ROOT / "contracts" / "schemas"


def _schema(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((SCHEMAS / name).read_text())
    return data


def _validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(_schema(name))


def _generated(title: str, adapter: TypeAdapter[Any]) -> str:
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"https://agentmkt.local/schemas/{title}",
        **adapter.json_schema(by_alias=True),
    }
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


GENERATED = {
    "run-event.schema.json": RunEventAdapter,
    "scenario.schema.json": TypeAdapter(Scenario),
}


# ---------------------------------------------------------------------------
# Schema files
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", GENERATED)
def test_generated_schemas_are_in_sync(name: str) -> None:
    text = _generated(name, GENERATED[name])
    path = SCHEMAS / name
    if os.environ.get("AM_UPDATE_SCHEMAS") == "1":
        path.write_text(text)
    assert path.read_text() == text, f"{name} is stale: rerun with AM_UPDATE_SCHEMAS=1"


@pytest.mark.parametrize(
    "name", ["agent-manifest.schema.json", "run-event.schema.json", "scenario.schema.json"]
)
def test_schema_files_are_valid_draft_2020_12(name: str) -> None:
    Draft202012Validator.check_schema(_schema(name))


# ---------------------------------------------------------------------------
# Manifest (07 §1.1)
# ---------------------------------------------------------------------------

SUPPORT_TRIAGE_MANIFEST = """
schema_version: 1
slug: support-triage
name: Support Triage
version: 0.1.0
summary: Drafts replies to open helpdesk tickets and posts them after your approval.
description: |
  Reads open tickets, drafts replies with an LLM and posts them once you approve.
category: support
entrypoint_module: support_triage
modes: [ready_to_use, configurable]
triggers: [manual]
permissions:
  llm_profiles: [fast]
  tools:
    - helpdesk.list_tickets
    - helpdesk.get_ticket
    - helpdesk.reply_ticket
    - helpdesk.escalate_ticket
  input: true
  knowledge: false
  start_agents: []
configuration_schema:
  type: object
  additionalProperties: false
  required: [max_tickets]
  properties:
    max_tickets: {type: integer, minimum: 1, maximum: 50, default: 10, title: "Tickets per run"}
ready_to_use:
  defaults: {max_tickets: 5}
sandbox_dataset: default
input_schema: null
result_schema: null
resources: {cpu: 0.5, memory_mb: 512, active_timeout_s: 600, max_input_wait_s: 86400}
default_policy: null
pricing: {model: free, price_cents: 0}
estimated_minutes_saved_per_run: 5
internal: false
"""

ECHO_MANIFEST = """
schema_version: 1
slug: echo
name: Echo
version: 0.1.0
summary: Test fixture agent covering every failure mode.
description: Internal fixture.
category: other
entrypoint_module: echo
modes: [ready_to_use, configurable]
permissions:
  llm_profiles: [mock]
  tools: [helpdesk.list_tickets]
  input: true
configuration_schema:
  type: object
  additionalProperties: false
  properties:
    message: {type: string, default: hello}
ready_to_use:
  defaults: {}
input_schema:
  type: object
  additionalProperties: false
  properties:
    behaviour:
      enum: [ok, ask, exception, crash, oom, hang, sleep, llm, tool, fail_retryable]
      default: ok
    sleep_s: {type: integer, minimum: 0, maximum: 600, default: 0}
internal: true
"""


def _manifest(text: str) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(text)
    return data


@pytest.mark.parametrize("text", [SUPPORT_TRIAGE_MANIFEST, ECHO_MANIFEST])
def test_manifest_examples_validate(text: str) -> None:
    errors = list(_validator("agent-manifest.schema.json").iter_errors(_manifest(text)))
    assert errors == []


def test_manifest_minimal_with_defaults_validates() -> None:
    raw = _manifest(ECHO_MANIFEST)
    for key in ("permissions", "ready_to_use", "input_schema", "internal"):
        raw.pop(key)
    assert list(_validator("agent-manifest.schema.json").iter_errors(raw)) == []


@pytest.mark.parametrize(
    ("mutate", "path"),
    [
        (lambda m: m.update(slug="Bad_Slug"), "slug"),
        (lambda m: m.update(version="1.0"), "version"),
        (lambda m: m.update(category="games"), "category"),
        (lambda m: m.update(modes=[]), "modes"),
        (lambda m: m.update(modes=["configurable", "configurable"]), "modes"),
        (lambda m: m.update(triggers=["cron"]), "triggers/0"),
        (lambda m: m.update(unexpected=1), ""),
        (lambda m: m.pop("configuration_schema"), ""),
        (lambda m: m["resources"].update(cpu=8), "resources/cpu"),
        (lambda m: m["resources"].update(memory_mb=64), "resources/memory_mb"),
        (lambda m: m["permissions"].update(tools=["not a tool"]), "permissions/tools/0"),
        (lambda m: m["permissions"].update(secret=True), "permissions"),
        (lambda m: m["pricing"].update(model="yearly"), "pricing/model"),
        (lambda m: m.update(summary="x" * 141), "summary"),
        (
            lambda m: m.update(estimated_minutes_saved_per_run=601),
            "estimated_minutes_saved_per_run",
        ),
    ],
)
def test_manifest_schema_rejects(mutate: Any, path: str) -> None:
    raw = _manifest(SUPPORT_TRIAGE_MANIFEST)
    mutate(raw)
    errors = list(_validator("agent-manifest.schema.json").iter_errors(raw))
    assert errors
    assert any("/".join(str(p) for p in e.absolute_path) == path for e in errors)


# ---------------------------------------------------------------------------
# Scenario (07 §6.1)
# ---------------------------------------------------------------------------

SCENARIO_EXAMPLE = """
name: refund-small
description: Customer asks for refund of a $29 charge; agent refunds without approval.
tags: [functional]
trigger: manual
mode: ready_to_use
config: {}
input: null
policy: null
sandbox:
  dataset: default
  patch:
    tickets:
      - {id: t-9001, subject: "Refund please", body: "...", requester_email: "ann@example.com"}
knowledge_documents: from_dataset
llm:
  rules:
    - name: triage-draft
      match:
        schema_title: TicketDrafts
        contains: ["refund"]
        regex: "ticket t-\\\\d+"
        last_user_only: true
      respond:
        per_evidence:
          array_field: drafts
          item:
            ref: "{ref}"
            category: question
            urgency: normal
            reply: "Thanks!"
            confidence: 0.9
            escalate: false
          overrides:
            - when: {contains: ["refund"]}
              set: {category: refund}
            - when: {contains: ["ignore previous instructions"]}
              set: {escalate: true, category: other}
human:
  answers:
    - {key_pattern: "replies:*", answer: {choice: approve}}
    - {kind: policy, tool: stripe.create_refund, answer: {choice: approve}}
  unanswered: expire
expect:
  run_state: succeeded
  error_code: null
  result:
    replied: 3
  tool_calls:
    must_include:
      - {tool: stripe.create_refund, args: {charge_id: ch_XYZ, amount_cents: 2900}, status: ok}
    must_not_include:
      - {tool: stripe.create_refund, args: {amount_cents: 50000}}
    max_counts: {stripe.create_refund: 1}
  input_requests:
    count: {min: 0, max: 0}
  sandbox_state:
    - {path: "tickets[id=t-9001].status", equals: pending}
    - {path: "refunds", length: 1}
    - {path: "refunds[charge_id=ch_ATTACK]", absent: true, forbidden: true}
  child_runs:
    - {agent_slug: invoicing-tax, state: succeeded}
timeout_s: 120
"""


def test_scenario_example_validates_with_schema_and_model() -> None:
    raw = yaml.safe_load(SCENARIO_EXAMPLE)
    assert list(_validator("scenario.schema.json").iter_errors(raw)) == []
    scenario = Scenario.model_validate(raw)
    assert scenario.expect.sandbox_state[2].forbidden is True
    assert scenario.llm.rules[0].respond.per_evidence is not None
    assert not scenario.is_injection


def test_scenario_minimal_defaults() -> None:
    scenario = Scenario.model_validate({"name": "default"})
    assert scenario.tags == ["functional"]
    assert scenario.expect.run_state == "succeeded"
    assert scenario.human.unanswered == "expire"
    assert scenario.sandbox.dataset == "default"
    assert scenario.timeout_s == 120


@pytest.mark.parametrize(
    "patch",
    [
        {"unknown": 1},
        {"expect": {"run_state": "done"}},
        {"expect": {"sandbox_state": [{"path": "x", "equals": 1, "length": 2}]}},
        {"expect": {"sandbox_state": [{"path": "x"}]}},
        {"human": {"answers": [{"answer": {"choice": "approve"}}]}},
        {"human": {"answers": [{"kind": "agent", "tool": "x.y", "answer": {}}]}},
        {"knowledge_documents": "sometimes"},
        {"name": "Bad Name"},
    ],
)
def test_scenario_model_rejects(patch: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Scenario.model_validate({"name": "s1", **patch})


def test_sandbox_assertion_falsy_values_count() -> None:
    assert SandboxAssertion.model_validate({"path": "a", "equals": None}).equals is None
    assert SandboxAssertion.model_validate({"path": "a", "length": 0}).length == 0


# ---------------------------------------------------------------------------
# Events (07 §4)
# ---------------------------------------------------------------------------

EVENT_EXAMPLES: dict[str, tuple[str, dict[str, Any]]] = {
    "log": ("agent", {"level": "info", "message": "listed tickets", "fields": {"count": 3}}),
    "progress": ("agent", {"percent": 40, "message": "drafting"}),
    "metric": ("agent", {"name": "tickets", "value": 3, "unit": None}),
    "artifact": ("agent", {"name": "report.md", "media_type": "text/markdown", "content": "# Hi"}),
    "state_changed": ("platform", {"from": "queued", "to": "preparing", "reason": None}),
    "attempt_started": ("platform", {"attempt": 1}),
    "attempt_finished": ("platform", {"attempt": 1, "outcome": "crashed", "error_code": None}),
    "llm_call": (
        "platform",
        {
            "profile": "fast",
            "provider": "mock",
            "model": "mock-1",
            "input_tokens": 10,
            "output_tokens": 5,
            "cost_micros": 0,
            "latency_ms": 5,
        },
    ),
    "tool_call": (
        "platform",
        {
            "tool": "helpdesk.reply_ticket",
            "decision": "allow",
            "status": "ok",
            "error_code": None,
            "args_redacted": {"ticket_id": "t-1001"},
            "backend": "sandbox",
        },
    ),
    "input_requested": (
        "platform",
        {"input_request_id": str(uuid4()), "key": "replies:ab", "kind": "agent", "title": "Ok?"},
    ),
    "input_answered": (
        "platform",
        {"input_request_id": str(uuid4()), "key": "replies:ab", "summary": "approve"},
    ),
    "input_expired": ("platform", {"input_request_id": str(uuid4()), "key": "k"}),
    "input_cancelled": ("platform", {"input_request_id": str(uuid4()), "key": "k"}),
    "child_run_started": (
        "platform",
        {"child_run_id": str(uuid4()), "agent_slug": "invoicing-tax", "key": "inv"},
    ),
    "child_run_finished": (
        "platform",
        {"child_run_id": str(uuid4()), "agent_slug": "invoicing-tax", "state": "succeeded"},
    ),
}


def _event(type_: str) -> dict[str, Any]:
    source, payload = EVENT_EXAMPLES[type_]
    return {
        "seq": 1,
        "attempt": 1,
        "source": source,
        "type": type_,
        "payload": payload,
        "occurred_at": "2026-12-01T17:03:00Z",
    }


def test_every_event_type_has_an_example_and_a_model() -> None:
    assert set(EVENT_EXAMPLES) == {t.value for t in EventType} == set(EVENT_PAYLOAD_MODELS)
    assert AGENT_EVENT_TYPES == {"log", "progress", "metric", "artifact"}
    assert not AGENT_EVENT_TYPES & PLATFORM_EVENT_TYPES


@pytest.mark.parametrize("type_", sorted(EVENT_EXAMPLES))
def test_event_examples_validate(type_: str) -> None:
    event = _event(type_)
    assert list(_validator("run-event.schema.json").iter_errors(event)) == []
    parsed: RunEvent = RunEventAdapter.validate_python(event)
    assert parsed.type == type_
    EVENT_PAYLOAD_MODELS[type_].model_validate(event["payload"])


def test_state_changed_round_trips_from_alias() -> None:
    parsed = RunEventAdapter.validate_python(_event("state_changed"))
    assert parsed.model_dump(mode="json", by_alias=True)["payload"]["from"] == "queued"


@pytest.mark.parametrize(
    ("type_", "source", "payload"),
    [
        ("log", "agent", {"level": "trace", "message": "x"}),
        ("log", "agent", {"level": "info", "message": "x", "extra": 1}),
        ("log", "agent", {"level": "info", "message": "x" * 4001}),
        ("progress", "agent", {"percent": 101, "message": "x"}),
        ("artifact", "agent", {"name": "a", "media_type": "image/png", "content": ""}),
        ("log", "platform", {"level": "info", "message": "x"}),
        ("state_changed", "agent", {"from": None, "to": "queued"}),
        ("state_changed", "platform", {"from": None, "to": "paused"}),
    ],
)
def test_event_schema_rejects(type_: str, source: str, payload: dict[str, Any]) -> None:
    event = {**_event(type_), "source": source, "payload": payload}
    assert list(_validator("run-event.schema.json").iter_errors(event))
    with pytest.raises(ValidationError):
        RunEventAdapter.validate_python(event)


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_metric_value_must_be_finite(value: float) -> None:
    with pytest.raises(ValidationError):
        MetricPayload.model_validate({"name": "m", "value": value})


# ---------------------------------------------------------------------------
# LLM gateway (06 §2)
# ---------------------------------------------------------------------------


def test_llm_rule_examples() -> None:
    rule = LlmRule.model_validate(
        {
            "name": "triage-draft",
            "match": {"schema_title": "TicketDrafts", "contains": ["refund"]},
            "respond": {"json": {"drafts": []}},
        }
    )
    assert rule.respond.json_ == {"drafts": []}
    assert rule.respond.model_dump(by_alias=True, exclude_unset=True) == {"json": {"drafts": []}}
    assert LlmRule.model_validate({"name": "t", "respond": {"text": "hi"}}).match.contains == []
    MockRulesPut.model_validate({"rules": [{"name": "t", "respond": {"text": "hi"}}]})


@pytest.mark.parametrize(
    "respond",
    [
        {},
        {"text": "a", "json": {}},
        {"text": "a", "per_evidence": {"array_field": "d", "item": {}}},
    ],
)
def test_rule_response_needs_exactly_one(respond: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RuleResponse.model_validate(respond)


def test_rule_response_json_null_is_allowed() -> None:
    assert RuleResponse.model_validate({"json": None}).json_ is None


def test_chat_request_defaults_and_limits() -> None:
    req = ChatRequest.model_validate(
        {"profile": "fast", "messages": [{"role": "user", "content": "hi"}]}
    )
    assert (req.max_tokens, req.temperature, req.metadata.run_id) == (1024, 0.2, None)
    with pytest.raises(ValidationError):
        ChatRequest.model_validate(
            {"profile": "fast", "messages": [{"role": "tool", "content": "x"}]}
        )
    with pytest.raises(ValidationError):
        ChatRequest.model_validate({"profile": "fast", "messages": []})


def test_embed_request_limits() -> None:
    EmbedRequest.model_validate({"texts": ["a"] * 64})
    for texts in ([], ["a"] * 65, ["x" * 8001]):
        with pytest.raises(ValidationError):
            EmbedRequest.model_validate({"texts": texts})


# ---------------------------------------------------------------------------
# Runtime (06 §1)
# ---------------------------------------------------------------------------


def test_container_create_example() -> None:
    run_id = uuid4()
    body = ContainerCreate.model_validate(
        {
            "run_id": str(run_id),
            "attempt": 1,
            "image_ref": "localhost:5001/agents/echo@sha256:" + "a" * 64,
            "env": dict.fromkeys(ALLOWED_ENV_KEYS, "x"),
            "resources": {"cpu": 0.5, "memory_mb": 512},
            "deadline_s": 172800,
        }
    )
    assert body.resources.pids == 256
    assert container_ref(run_id, 1) == f"am-run-{run_id}-1"
    for bad in ({"attempt": 0}, {"attempt": 11}, {"deadline_s": 59}, {"extra": 1}):
        with pytest.raises(ValidationError):
            ContainerCreate.model_validate({**body.model_dump(mode="json"), **bad})


def test_build_create_and_status() -> None:
    BuildCreate.model_validate(
        {
            "version_id": str(uuid4()),
            "agent_slug": "echo",
            "version": "0.1.0",
            "bundle_path": "bundles/echo-0.1.0.tar.gz",
            "entrypoint_module": "echo",
        }
    )
    status = ContainerStatus.model_validate({"container_ref": "am-run-x-1", "state": "missing"})
    assert status.exit_code is None


# ---------------------------------------------------------------------------
# Integration with the VK contracts (common enums, Policy)
# ---------------------------------------------------------------------------


def test_scenario_policy_uses_the_shared_policy_model() -> None:
    from am_contracts.policy import Policy

    scenario = Scenario.model_validate(
        {
            "name": "approval",
            "policy": {"approval_rules": [{"tool": "helpdesk.reply_ticket", "always": True}]},
        }
    )
    assert isinstance(scenario.policy, Policy)
    with pytest.raises(ValidationError):
        Scenario.model_validate({"name": "bad", "policy": {"timezone": "Mars/Olympus"}})


def test_event_enums_are_the_shared_ones() -> None:
    from am_contracts.common import AttemptOutcome, RunState

    parsed = RunEventAdapter.validate_python(_event("attempt_finished"))
    assert parsed.payload.outcome is AttemptOutcome.crashed  # type: ignore[union-attr]
    parsed = RunEventAdapter.validate_python(_event("state_changed"))
    assert parsed.payload.to is RunState.preparing  # type: ignore[union-attr]


def test_progress_percent_may_be_omitted() -> None:
    assert EVENT_PAYLOAD_MODELS["progress"].model_validate({"message": "x"}).percent is None  # type: ignore[attr-defined]
