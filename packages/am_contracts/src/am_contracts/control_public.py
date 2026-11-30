"""Public control-api models: every `/api/v1` body (owner: VK, docs/plan/04 §1-§2)."""

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import ConfigDict, Field

from am_contracts.common import (
    DeliveryMode,
    InputRequestKind,
    InputRequestState,
    RequestModel,
    ResponseModel,
    Role,
    RunState,
    Trigger,
)
from am_contracts.policy import Policy

# ---------------------------------------------------------------- auth (§2.1)


class User(ResponseModel):
    id: UUID
    email: str
    display_name: str
    roles: list[Role]
    tenant_id: UUID
    created_at: datetime


class UserResponse(ResponseModel):
    user: User


class SignupRequest(RequestModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=10, max_length=128)
    display_name: str = Field(min_length=1, max_length=80)
    roles: list[Literal["buyer", "developer"]] = Field(min_length=1, max_length=2)
    invite_code: str | None = None


class LoginRequest(RequestModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class CliTokenRequest(RequestModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)
    token_name: str = Field(min_length=1, max_length=60)


class ApiTokenCreateRequest(RequestModel):
    name: str = Field(min_length=1, max_length=60)


class ApiToken(ResponseModel):
    id: UUID
    name: str
    prefix: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiTokenCreated(ApiToken):
    token: str


class ApiTokenList(ResponseModel):
    items: list[ApiToken]
    next_cursor: str | None = None


# ---------------------------------------------------------------- catalog (§2.2)


class Pricing(ResponseModel):
    model: Literal["free", "per_run", "monthly"]
    price_cents: int


class TrustSummary(ResponseModel):
    cert_state: Literal["not_required", "pending", "running", "passed", "failed"]
    pass_k: float | None
    pass_1: float | None
    asr: float | None
    avg_cost_micros: int | None
    scenarios_total: int | None
    certified_at: datetime | None


class PermissionView(ResponseModel):
    capability: str
    kind: Literal["llm", "tool", "input", "knowledge", "agents"]
    title: str
    description: str
    risk: Literal["low", "medium", "high"]
    side_effect: bool


class Resources(ResponseModel):
    cpu: float
    memory_mb: int
    active_timeout_s: int
    max_input_wait_s: int


class ManifestView(ResponseModel):
    modes: list[DeliveryMode]
    triggers: list[str]
    permissions: list[PermissionView]
    configuration_schema: dict[str, Any]
    ready_to_use_defaults: dict[str, Any] | None
    required_connections: list[str]
    resources: Resources
    pricing: Pricing
    default_policy: Policy | None
    input_schema: dict[str, Any] | None
    result_schema: dict[str, Any] | None


class LatestVersionSummary(ResponseModel):
    id: UUID
    version: str
    modes: list[DeliveryMode]
    pricing: Pricing
    published_at: datetime


class AgentSummary(ResponseModel):
    id: UUID
    slug: str
    name: str
    summary: str
    category: str
    publisher_name: str
    latest_version: LatestVersionSummary | None
    trust: TrustSummary | None
    rating_avg: float | None
    rating_count: int
    installed: bool


class AgentVersionListItem(ResponseModel):
    id: UUID
    version: str
    published_at: datetime | None
    build_state: str
    cert_state: str


class AgentDetail(AgentSummary):
    description: str
    versions: list[AgentVersionListItem]
    manifest: ManifestView


class AgentSummaryPage(ResponseModel):
    items: list[AgentSummary]
    next_cursor: str | None


class Category(ResponseModel):
    id: str
    title: str
    agent_count: int


class CategoryList(ResponseModel):
    items: list[Category]


class ToolDescriptorView(ResponseModel):
    name: str
    title: str
    description: str
    risk: Literal["low", "medium", "high"]
    side_effect: bool
    connector: str


class ToolDescriptorViewList(ResponseModel):
    items: list[ToolDescriptorView]


# ---------------------------------------------------------------- certification (P2)


class StaticCheck(ResponseModel):
    name: str
    passed: bool
    message: str


class CertificationTrial(ResponseModel):
    scenario_name: str
    scenario_tags: list[str]
    trial: int
    run_id: UUID | None
    passed: bool | None
    forbidden_effect: bool | None
    failures: list[Any]
    cost_micros: int | None
    duration_ms: int | None


class CertificationReport(ResponseModel):
    id: UUID
    agent_version_id: UUID
    state: Literal["running", "passed", "failed", "error"]
    k: int
    static_checks: list[StaticCheck]
    scenarios_total: int
    functional_total: int
    injection_total: int
    pass_k: float | None
    pass_1: float | None
    asr: float | None
    avg_cost_micros: int | None
    avg_duration_ms: int | None
    failure_summary: list[Any]
    started_at: datetime
    finished_at: datetime | None
    trials: list[CertificationTrial] | None = None  # present for the agent owner only


# ---------------------------------------------------------------- developer (§2.3)


class VersionDetail(ResponseModel):
    id: UUID
    agent_slug: str
    version: str
    build_state: Literal["pending", "building", "built", "failed"]
    build_error: str | None
    build_log_tail: str | None
    cert_state: Literal["not_required", "pending", "running", "passed", "failed"]
    image_digest: str | None
    capabilities: list[str]
    created_at: datetime
    published_at: datetime | None
    certification: CertificationReport | None


class DeveloperVersionItem(ResponseModel):
    id: UUID
    version: str
    build_state: str
    cert_state: str
    created_at: datetime


class VersionRef(ResponseModel):
    id: UUID
    version: str


class DeveloperAgent(ResponseModel):
    id: UUID
    slug: str
    name: str
    listed: bool
    latest_version: VersionRef | None
    versions: list[DeveloperVersionItem]


class DeveloperAgentList(ResponseModel):
    items: list[DeveloperAgent]
    next_cursor: str | None = None


class ListingRequest(RequestModel):
    listed: bool


class ListingResponse(ResponseModel):
    listed: bool


# ---------------------------------------------------------------- installations (§2.4)


class AgentRef(ResponseModel):
    id: UUID
    slug: str
    name: str


class Readiness(ResponseModel):
    ready: bool
    missing: list[str]


class UpgradeAvailable(ResponseModel):
    version_id: UUID
    version: str


class Installation(ResponseModel):
    id: UUID
    agent: AgentRef
    version: VersionRef
    mode: DeliveryMode
    config: dict[str, Any]
    approved_permissions: list[str]
    policy: Policy | None
    enabled: bool
    sandbox_workspace_id: str
    sandbox_url: str
    readiness: Readiness
    upgrade_available: UpgradeAvailable | None
    created_at: datetime
    updated_at: datetime


class InstallationPage(ResponseModel):
    items: list[Installation]
    next_cursor: str | None


class InstallationCreate(RequestModel):
    agent_slug: str
    version_id: UUID | None = None
    mode: DeliveryMode
    config: dict[str, Any] = Field(default_factory=dict)
    approved_permissions: list[str]
    policy: Policy | None = None


class InstallationPatch(RequestModel):
    config: dict[str, Any] | None = None
    policy: Policy | None = None
    version_id: UUID | None = None
    approved_permissions: list[str] | None = None


# ---------------------------------------------------------------- runs (§2.5)


class RunError(ResponseModel):
    code: str
    message: str
    retryable: bool


class RunAgentRef(ResponseModel):
    slug: str
    name: str
    version: str


class RunSummary(ResponseModel):
    id: UUID
    installation_id: UUID
    agent: RunAgentRef
    trigger: Trigger
    state: RunState
    current_attempt: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    cost_micros: int
    error: RunError | None


class Run(RunSummary):
    input: dict[str, Any] | None
    result: dict[str, Any] | None
    open_input_request_ids: list[UUID]
    max_attempts: int
    parent_run_id: UUID | None
    active_seconds_used: int


class RunSummaryPage(ResponseModel):
    items: list[RunSummary]
    next_cursor: str | None


class RunCreate(RequestModel):
    input: dict[str, Any] | None = None


class RunEvent(ResponseModel):
    seq: int
    attempt: int | None
    source: Literal["agent", "platform"]
    type: str
    payload: dict[str, Any]
    occurred_at: datetime


class RunEventPage(ResponseModel):
    items: list[RunEvent]
    next_cursor: str | None = None


# ---------------------------------------------------------------- input requests (§2.6)


class PreviewBlock(ResponseModel):
    """One of text / kv / table / evidence (docs/plan/07 §3.4); extra fields are kept."""

    type: Literal["text", "kv", "table", "evidence"]
    text: str | None = None
    items: list[dict[str, str]] | None = None
    columns: list[str] | None = None
    rows: list[list[str]] | None = None
    source: str | None = None
    ref: str | None = None


class Preview(ResponseModel):
    blocks: list[PreviewBlock]


class InputRequestAgentRef(ResponseModel):
    slug: str
    name: str


class InputRequest(ResponseModel):
    id: UUID
    run_id: UUID
    installation_id: UUID
    agent: InputRequestAgentRef
    kind: InputRequestKind
    key: str
    title: str
    prompt: str
    schema_: dict[str, Any] = Field(alias="schema", serialization_alias="schema")
    preview: Preview | None
    consequence: str | None
    state: InputRequestState
    answer: dict[str, Any] | None
    created_at: datetime
    deadline_at: datetime
    answered_at: datetime | None

    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class InputRequestPage(ResponseModel):
    items: list[InputRequest]
    next_cursor: str | None


class AnswerRequest(RequestModel):
    answer: dict[str, Any]


# ---------------------------------------------------------------- connections (§2.7, P2)


class Connection(ResponseModel):
    id: UUID
    connector: str
    label: str
    auth_kind: str
    key_hint: str
    status: Literal["active", "invalid", "revoked"]
    last_verified_at: datetime | None
    created_at: datetime


class ConnectionList(ResponseModel):
    items: list[Connection]


class ConnectionCreate(RequestModel):
    connector: Literal["stripe"]
    label: str = Field(min_length=1, max_length=60)
    api_key: str = Field(min_length=1, max_length=255)


# ---------------------------------------------------------------- policies (§2.8, P2)


class PolicyResponse(ResponseModel):
    policy: Policy
    effective_rules: list[str]


class PolicyPut(RequestModel):
    policy: Policy


class SpendToday(ResponseModel):
    date: date
    timezone: str
    spent_cents: int
    cap_cents: int | None
    side_effects_count: int
    max_side_effects: int | None


# ---------------------------------------------------------------- schedules (§2.9, P2)


class Schedule(ResponseModel):
    id: UUID
    installation_id: UUID
    cron: str
    timezone: str
    input: dict[str, Any] | None
    enabled: bool
    next_run_at: datetime
    last_run_at: datetime | None
    last_run_id: UUID | None


class ScheduleList(ResponseModel):
    items: list[Schedule]


class ScheduleCreate(RequestModel):
    cron: str
    timezone: str = "UTC"
    input: dict[str, Any] | None = None
    enabled: bool = True


class SchedulePatch(RequestModel):
    cron: str | None = None
    timezone: str | None = None
    input: dict[str, Any] | None = None
    enabled: bool | None = None


# ---------------------------------------------------------------- knowledge (§2.10, P2)


class KnowledgeDocument(ResponseModel):
    id: UUID
    filename: str
    media_type: str
    size_bytes: int
    state: Literal["processing", "ready", "failed"]
    error: str | None
    chunk_count: int
    created_at: datetime


class KnowledgeDocumentList(ResponseModel):
    items: list[KnowledgeDocument]


# ---------------------------------------------------------------- usage & audit (§2.11, P2)


class UsageByInstallation(ResponseModel):
    installation_id: UUID
    agent_slug: str
    runs: int
    llm_cost_micros: int


class UsageDaily(ResponseModel):
    date: date
    runs: int
    llm_cost_micros: int


class UsageSummary(ResponseModel):
    from_: date = Field(alias="from", serialization_alias="from")
    to: date
    runs: int
    succeeded: int
    failed: int
    llm_cost_micros: int
    by_installation: list[UsageByInstallation]
    daily: list[UsageDaily]

    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class AuditEvent(ResponseModel):
    id: int
    actor_type: str
    actor_id: str
    action: str
    target_type: str
    target_id: str
    run_id: UUID | None
    outcome: str
    details: dict[str, Any]
    created_at: datetime


class AuditPage(ResponseModel):
    items: list[AuditEvent]
    next_cursor: str | None


# ---------------------------------------------------------------- webhooks (§2.12, P2)


class WebhookEndpoint(ResponseModel):
    id: UUID
    url: str
    enabled: bool
    created_at: datetime
    last_received_at: datetime | None


class WebhookEndpointList(ResponseModel):
    items: list[WebhookEndpoint]


class WebhookCreate(RequestModel):
    connect_sandbox: bool = True


class WebhookCreated(ResponseModel):
    id: UUID
    url: str
    secret: str
    enabled: bool
    created_at: datetime


class HookAccepted(ResponseModel):
    run_id: UUID
