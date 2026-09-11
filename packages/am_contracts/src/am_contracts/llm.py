"""LLM gateway API models and the mock-LLM rule format (owner NG; docs/plan/06 §2).

Callers: the broker (chat), control-api and worker (embed, per-run mock rules).
`LlmRule` is also the `llm.rules` format of scenario files (07 §6.1); the rule engine
that interprets it lives in `am_llm_rules`.
"""

from enum import StrEnum
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Response(BaseModel):
    model_config = ConfigDict(extra="ignore")


EMBEDDING_DIM = 384
#: Known profile names. The gateway answers `400 UNKNOWN_PROFILE` for anything else, so
#: `ChatRequest.profile` is a plain string rather than this enum.
PROFILE_NAMES: tuple[str, ...] = ("fast", "smart", "local", "mock")


class ProviderMode(StrEnum):
    mock = "mock"
    real = "real"


# ---------------------------------------------------------------------------
# Chat (06 §2.1, §2.3)
# ---------------------------------------------------------------------------


class ChatMessage(_Request):
    role: Literal["system", "user", "assistant"]
    content: str


class ChatMetadata(_Request):
    run_id: UUID | None = None
    tenant_id: UUID | None = None


class ChatRequest(_Request):
    """`POST /internal/v1/chat`."""

    profile: str = Field(min_length=1, max_length=32)
    messages: list[ChatMessage] = Field(min_length=1)
    response_schema: dict[str, Any] | None = None
    max_tokens: int = Field(default=1024, ge=1, le=8192)
    temperature: float = Field(default=0.2, ge=0.0, le=1.0)
    metadata: ChatMetadata = Field(default_factory=ChatMetadata)


class Usage(_Response):
    input_tokens: int
    output_tokens: int


class ChatResponse(_Response):
    content: str
    parsed: Any | None = None
    model: str
    provider: str
    usage: Usage
    cost_micros: int
    latency_ms: int


class StructuredOutputInvalidDetails(_Response):
    """`details` of `422 STRUCTURED_OUTPUT_INVALID` (usage summed over both provider calls)."""

    raw: str
    validation_errors: list[str]
    usage: Usage
    cost_micros: int
    model: str
    provider: str


# ---------------------------------------------------------------------------
# Embeddings, profiles, budget (06 §2.1, §2.2, §2.6, §2.7)
# ---------------------------------------------------------------------------


class EmbedRequest(_Request):
    """`POST /internal/v1/embed`: 1-64 texts, each ≤ 8000 chars."""

    texts: list[str] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def _text_lengths(self) -> Self:
        for i, text in enumerate(self.texts):
            if len(text) > 8000:
                raise ValueError(f"texts[{i}] is longer than 8000 characters")
        return self


class EmbedResponse(_Response):
    vectors: list[list[float]] = Field(description=f"L2-normalised, {EMBEDDING_DIM} floats each")
    model: str


class ProfileInfo(_Response):
    name: str
    provider: str
    model: str
    input_price_micros_per_mtok: int
    output_price_micros_per_mtok: int


class ProfilesResponse(_Response):
    mode: ProviderMode
    profiles: list[ProfileInfo]


class BudgetResponse(_Response):
    month: str = Field(pattern=r"^\d{4}-\d{2}$")
    spent_micros: int
    budget_micros: int


# ---------------------------------------------------------------------------
# Mock rules (06 §2.5), shared with scenario files (07 §6.1)
# ---------------------------------------------------------------------------


class RuleMatch(_Request):
    """All given conditions must hold. An empty match always matches."""

    schema_title: str | None = None
    contains: list[str] = Field(default_factory=list)
    regex: str | None = None
    last_user_only: bool = False


class EvidenceCondition(_Request):
    contains: list[str] = Field(min_length=1)


class EvidenceOverride(_Request):
    when: EvidenceCondition
    set: dict[str, Any]


class PerEvidence(_Request):
    """One `item` per evidence block found, with `{ref}` substituted; placed at `array_field`."""

    array_field: str = Field(min_length=1)
    item: dict[str, Any]
    overrides: list[EvidenceOverride] = Field(default_factory=list)


class RuleResponse(_Request):
    """Exactly one of `json`, `text` or `per_evidence`."""

    json_: Any | None = Field(default=None, alias="json")
    text: str | None = None
    per_evidence: PerEvidence | None = None

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    @model_validator(mode="after")
    def _exactly_one(self) -> Self:
        given = [n for n in ("json_", "text", "per_evidence") if n in self.model_fields_set]
        if len(given) != 1:
            raise ValueError("respond needs exactly one of json, text, per_evidence")
        return self


class LlmRule(_Request):
    name: str = Field(min_length=1, max_length=120)
    match: RuleMatch = Field(default_factory=RuleMatch)
    respond: RuleResponse


class MockRulesPut(_Request):
    """`PUT /internal/v1/mock-rules/runs/{run_id}` → `204`."""

    rules: list[LlmRule]


__all__ = [
    "EMBEDDING_DIM",
    "PROFILE_NAMES",
    "BudgetResponse",
    "ChatMessage",
    "ChatMetadata",
    "ChatRequest",
    "ChatResponse",
    "EmbedRequest",
    "EmbedResponse",
    "EvidenceCondition",
    "EvidenceOverride",
    "LlmRule",
    "MockRulesPut",
    "PerEvidence",
    "ProfileInfo",
    "ProfilesResponse",
    "ProviderMode",
    "RuleMatch",
    "RuleResponse",
    "StructuredOutputInvalidDetails",
    "Usage",
]
