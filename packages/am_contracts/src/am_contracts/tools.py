"""Tool catalog models and loader (owner: SP; docs/plan/05 §6, 02 §3).

`contracts/tools/tool-catalog.yaml` is the single source of truth for every tool a connector
exposes. The broker (execution), the control API (permission views, policy), `am_manifest`
(manifest validation) and the test kit all load it through `load_tool_catalog`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from jsonschema.validators import Draft202012Validator  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Risk = Literal["low", "medium", "high"]


class ConnectorDescriptor(BaseModel):
    """One tool family (docs/plan/05 §6.1)."""

    model_config = ConfigDict(extra="ignore")

    title: str
    live_backend: bool = False
    local: bool = False


class ToolDescriptor(BaseModel):
    """One tool, MCP-compatible (`name`, `description`, `input_schema`) plus platform fields.

    docs/plan/05 §6.1.
    """

    model_config = ConfigDict(extra="ignore")

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")
    title: str
    description: str
    risk: Risk
    side_effect: bool
    phase: int = Field(ge=1, le=3)
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    monetary_fact: str | None = None
    facts: list[str] = Field(default_factory=list)
    always_requires_approval: bool = False
    approval_title: str | None = None
    consequence: str | None = None

    @property
    def connector(self) -> str:
        return self.name.split(".", 1)[0]

    @property
    def short_name(self) -> str:
        return self.name.split(".", 1)[1]

    @field_validator("input_schema", "output_schema")
    @classmethod
    def _valid_json_schema(cls, v: dict[str, Any]) -> dict[str, Any]:
        Draft202012Validator.check_schema(v)
        return v

    @model_validator(mode="after")
    def _idempotency_key_reserved(self) -> ToolDescriptor:
        if "idempotency_key" in self.input_schema.get("properties", {}):
            raise ValueError(
                f"tool {self.name}: input_schema must not define 'idempotency_key' "
                "(reserved; added by the SDK/MCP layer)"
            )
        return self

    @model_validator(mode="after")
    def _monetary_fact_in_facts(self) -> ToolDescriptor:
        if self.monetary_fact is not None and self.monetary_fact not in self.facts:
            raise ValueError(f"tool {self.name}: monetary_fact must be listed in facts")
        return self


class ToolCatalog(BaseModel):
    """The full catalog (docs/plan/05 §6)."""

    model_config = ConfigDict(extra="ignore")

    version: int
    connectors: dict[str, ConnectorDescriptor]
    tools: list[ToolDescriptor]

    @model_validator(mode="after")
    def _connectors_known(self) -> ToolCatalog:
        unknown = {t.connector for t in self.tools} - set(self.connectors)
        if unknown:
            raise ValueError(f"tools reference unknown connectors: {sorted(unknown)}")
        return self

    @model_validator(mode="after")
    def _unique_names(self) -> ToolCatalog:
        names = [t.name for t in self.tools]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise ValueError(f"duplicate tool names: {sorted(dupes)}")
        return self

    def get(self, name: str) -> ToolDescriptor | None:
        return next((t for t in self.tools if t.name == name), None)

    def for_phase(self, phase: int) -> list[ToolDescriptor]:
        return [t for t in self.tools if t.phase <= phase]

    def side_effect_names(self) -> set[str]:
        return {t.name for t in self.tools if t.side_effect}


def load_tool_catalog(path: str | Path) -> ToolCatalog:
    """Parse and validate `contracts/tools/tool-catalog.yaml` (or an equivalent file)."""
    data = yaml.safe_load(Path(path).read_text())
    return ToolCatalog.model_validate(data)
