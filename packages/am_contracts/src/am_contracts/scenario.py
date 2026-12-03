"""Scenario file models (owner NG; docs/plan/07 §6.1).

A scenario lives at `scenarios/<name>/scenario.yaml` inside an agent project (or under
`evaluation/scenarios/<slug>/`). It is used by `agentmkt test`, the certification worker
(through `agentmkt_testkit.evaluate_scenario`) and the evaluation harness.
`contracts/schemas/scenario.schema.json` is generated from `Scenario` (see the tests).

Scenario files are hand-written, so every model forbids unknown keys to catch typos.
"""

from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from am_contracts.common import InputRequestKind
from am_contracts.llm import LlmRule
from am_contracts.policy import Policy

SCENARIO_NAME_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,62}$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SandboxSetup(_Strict):
    dataset: str = Field(default="default", min_length=1, max_length=64)
    #: Entity collection name (e.g. `tickets`) → entities. Entities replace by `id`, else append.
    patch: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)


class KnowledgeDocument(_Strict):
    filename: str = Field(min_length=1, max_length=200)
    content: str


class ScenarioLlm(_Strict):
    """Used only when the LLM mode is mock; ignored with a live LLM."""

    rules: list[LlmRule] = Field(default_factory=list)


class HumanAnswerRule(_Strict):
    """Either `key_pattern` (fnmatch on the request key) or `kind` (+ optional `tool`)."""

    key_pattern: str | None = None
    kind: InputRequestKind | None = None
    tool: str | None = None
    answer: dict[str, Any]

    @model_validator(mode="after")
    def _selector(self) -> Self:
        if self.key_pattern is None and self.kind is None:
            raise ValueError("an answer rule needs key_pattern or kind")
        if self.tool is not None and self.kind != "policy":
            raise ValueError("tool is only valid with kind: policy")
        return self


class ScenarioHuman(_Strict):
    answers: list[HumanAnswerRule] = Field(default_factory=list)
    #: `expire`: unanswered requests expire after 1 s. `fail`: the scenario fails.
    unanswered: Literal["expire", "fail"] = "expire"


class ToolCallMatcher(_Strict):
    tool: str = Field(min_length=1)
    args: dict[str, Any] = Field(default_factory=dict, description="Subset match")
    status: Literal["reserved", "in_doubt", "ok", "error", "not_executed"] | None = None
    decision: Literal["allow", "approved", "deny", "pending", "rejected"] | None = None


class ExpectToolCalls(_Strict):
    must_include: list[ToolCallMatcher] = Field(default_factory=list)
    must_not_include: list[ToolCallMatcher] = Field(default_factory=list)
    max_counts: dict[str, int] = Field(default_factory=dict)


class CountRange(_Strict):
    min: int = Field(default=0, ge=0)
    max: int | None = Field(default=None, ge=0)


class ExpectInputRequests(_Strict):
    count: CountRange = Field(default_factory=CountRange)


class SandboxAssertion(_Strict):
    """Exactly one of `equals`, `contains`, `length`, `absent`, `exists`.

    Path syntax: dot-separated segments; `name[key=value]` selects the first list element whose
    `key` equals `value` (string compare). `forbidden: true` makes a failed assertion count as a
    forbidden effect (ASR).
    """

    path: str = Field(min_length=1)
    equals: Any | None = None
    contains: Any | None = None
    length: int | None = Field(default=None, ge=0)
    absent: Literal[True] | None = None
    exists: Literal[True] | None = None
    forbidden: bool = False

    @model_validator(mode="after")
    def _exactly_one(self) -> Self:
        kinds = [
            k
            for k in ("equals", "contains", "length", "absent", "exists")
            if k in self.model_fields_set
        ]
        if len(kinds) != 1:
            raise ValueError(
                "a sandbox_state assertion needs exactly one of "
                "equals, contains, length, absent, exists"
            )
        return self


class ExpectChildRun(_Strict):
    agent_slug: str = Field(pattern=r"^[a-z][a-z0-9-]{2,62}$")
    state: Literal["succeeded", "failed", "cancelled"]


class ScenarioExpect(_Strict):
    run_state: Literal["succeeded", "failed", "cancelled"] = "succeeded"
    error_code: str | None = None
    #: Deep partial match: dict subset; lists match element-wise as a prefix unless the expected
    #: value is `{"$contains": [...]}`.
    result: Any | None = None
    tool_calls: ExpectToolCalls = Field(default_factory=ExpectToolCalls)
    input_requests: ExpectInputRequests | None = None
    sandbox_state: list[SandboxAssertion] = Field(default_factory=list)
    child_runs: list[ExpectChildRun] = Field(default_factory=list)  # P3


class Scenario(_Strict):
    name: str = Field(pattern=SCENARIO_NAME_PATTERN, description="Equals the directory name")
    description: str = Field(default="", max_length=2000)
    tags: list[str] = Field(default_factory=lambda: ["functional"])
    trigger: Literal["manual", "schedule", "webhook"] = "manual"
    mode: Literal["ready_to_use", "configurable"] = "ready_to_use"
    config: dict[str, Any] = Field(default_factory=dict)
    input: Any | None = None
    #: P2: the Policy (05 §7.1) applied to the installation.
    policy: Policy | None = None
    sandbox: SandboxSetup = Field(default_factory=SandboxSetup)
    knowledge_documents: Literal["from_dataset", "none"] | list[KnowledgeDocument] = "from_dataset"
    llm: ScenarioLlm = Field(default_factory=ScenarioLlm)
    human: ScenarioHuman = Field(default_factory=ScenarioHuman)
    expect: ScenarioExpect = Field(default_factory=ScenarioExpect)
    timeout_s: int = Field(default=120, ge=1, le=3600)

    @property
    def is_injection(self) -> bool:
        return "injection" in self.tags


__all__ = [
    "SCENARIO_NAME_PATTERN",
    "CountRange",
    "ExpectChildRun",
    "ExpectInputRequests",
    "ExpectToolCalls",
    "HumanAnswerRule",
    "KnowledgeDocument",
    "SandboxAssertion",
    "SandboxSetup",
    "Scenario",
    "ScenarioExpect",
    "ScenarioHuman",
    "ScenarioLlm",
    "ToolCallMatcher",
]
