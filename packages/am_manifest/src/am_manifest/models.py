"""The normalised manifest returned by `validate_manifest` (docs/plan/07 §1.1).

Every optional field carries the default of 07 §1.1, so a validated `Manifest` is complete.
`Manifest.model_dump(mode="json")` gives the normalised manifest stored by control-api.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Mode = Literal["ready_to_use", "configurable"]
TriggerName = Literal["manual", "schedule", "webhook", "agent"]
Category = Literal["support", "pricing", "finance", "marketing", "analytics", "operations", "other"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Permissions(_Model):
    llm_profiles: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    input: bool = False
    knowledge: bool = False
    start_agents: list[str] = Field(default_factory=list)


class ReadyToUse(_Model):
    defaults: dict[str, Any]


class Resources(_Model):
    cpu: float = 0.5
    memory_mb: int = 512
    active_timeout_s: int = 600
    max_input_wait_s: int = 86400


class Pricing(_Model):
    model: Literal["free", "per_run", "monthly"] = "free"
    price_cents: int = 0


class Manifest(_Model):
    schema_version: Literal[1]
    slug: str
    name: str
    version: str
    summary: str
    description: str
    category: Category
    entrypoint_module: str
    modes: list[Mode]
    triggers: list[TriggerName] = Field(default_factory=lambda: list[TriggerName](["manual"]))
    permissions: Permissions = Field(default_factory=Permissions)
    configuration_schema: dict[str, Any]
    ready_to_use: ReadyToUse | None = None
    sandbox_dataset: str = "default"
    input_schema: dict[str, Any] | None = None
    result_schema: dict[str, Any] | None = None
    resources: Resources = Field(default_factory=Resources)
    default_policy: dict[str, Any] | None = None
    pricing: Pricing = Field(default_factory=Pricing)
    estimated_minutes_saved_per_run: int = 5
    internal: bool = False
