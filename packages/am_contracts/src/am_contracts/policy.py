"""Policy model (owner: VK, docs/plan/05 §7.1).

JSON Schema: contracts/schemas/policy.schema.json.
"""

import re
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class WorkingHours(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: list[int] = Field(min_length=1, max_length=7)
    start: str
    end: str

    @field_validator("days")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        if any(d < 1 or d > 7 for d in v) or len(set(v)) != len(v):
            raise ValueError("days must be unique ISO weekdays 1..7")
        return v

    @field_validator("start", "end")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        if not _HHMM.match(v):
            raise ValueError("time must be HH:MM")
        return v

    @model_validator(mode="after")
    def _order(self) -> "WorkingHours":
        if self.start >= self.end:
            raise ValueError("start must be before end")
        return self


class AlwaysRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str
    always: Literal[True]


class FactRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str
    fact: str
    op: Literal["gt", "gte", "lt", "lte", "eq"]
    value: float


ApprovalRule = AlwaysRule | FactRule


class Policy(BaseModel):
    """An empty object `{}` means all defaults (05 §7.1)."""

    model_config = ConfigDict(extra="forbid")

    timezone: str = "UTC"
    spend_cap_cents_per_day: int | None = Field(default=None, ge=0)
    max_side_effects_per_day: int | None = Field(default=None, ge=0)
    working_hours: WorkingHours | None = None
    approval_rules: list[ApprovalRule] = Field(default_factory=list, max_length=20)
    blocked_tools: list[str] = Field(default_factory=list)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown IANA timezone: {v}") from exc
        return v


class PolicyDecision(BaseModel):
    model_config = ConfigDict(extra="ignore")

    decision: Literal["allow", "deny", "require_approval"]
    reason_code: str | None = None
    rule_index: int | None = None
    rule_text: str | None = None
