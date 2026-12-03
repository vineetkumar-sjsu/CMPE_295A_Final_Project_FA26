"""Wire models for the broker's `/internal/v1` (owner: SP; docs/plan/05 §5, 02 §3)."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RunTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    attempt: int
    tenant_id: UUID
    installation_id: UUID
    agent_version_id: UUID
    agent_slug: str
    mode: str
    capabilities: list[str]
    ttl_s: Annotated[int, Field(ge=60, le=7200)] = 7200
    llm_profile_override: str | None = None  # P3


class RunTokenResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    token: str
    expires_at: str


class SecretsRequest(BaseModel):
    """P2."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID
    connector: str
    auth_kind: str
    plaintext: dict[str, Any]
    verify: bool = True


class SecretsResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ciphertext_b64: str
    key_version: int
    verified: bool
    error_code: str | None = None


class ToolsResponse(BaseModel):
    """`GET /internal/v1/tools` -> catalog view for control-api."""

    model_config = ConfigDict(extra="ignore")

    items: list[dict[str, Any]]
