import type {
  ToolDescriptorView,
  AgentDetail,
  AgentSummary,
  InputRequest,
  Installation,
  Run,
  RunEvent,
  RunSummary,
  VersionDetail,
} from "../api/types";

export const AGENT_ID = "11111111-1111-4111-8111-111111111111";
export const VERSION_ID = "22222222-2222-4222-8222-222222222222";
export const INSTALLATION_ID = "33333333-3333-4333-8333-333333333333";
export const RUN_ID = "44444444-4444-4444-8444-444444444444";
export const REQUEST_ID = "55555555-5555-4555-8555-555555555555";

export const supportTriageSummary: AgentSummary = {
  id: AGENT_ID,
  slug: "support-triage",
  name: "Support Triage",
  summary: "Drafts replies to open helpdesk tickets and posts them after your approval.",
  category: "support",
  publisher_name: "Demo Developer",
  latest_version: {
    id: VERSION_ID,
    version: "0.1.0",
    modes: ["ready_to_use", "configurable"],
    pricing: { model: "free", price_cents: 0 },
    published_at: "2026-12-01T10:00:00Z",
  },
  trust: null,
  rating_avg: null,
  rating_count: 0,
  installed: false,
};

export const configurationSchema = {
  type: "object",
  additionalProperties: false,
  required: ["max_tickets"],
  properties: {
    max_tickets: {
      type: "integer",
      minimum: 1,
      maximum: 50,
      default: 10,
      title: "Tickets per run",
    },
    tone: {
      type: "string",
      enum: ["friendly", "formal", "concise"],
      default: "friendly",
      title: "Tone of the replies",
    },
    sign_off: { type: "string", maxLength: 100, default: "— Support Team", title: "Sign-off" },
  },
};

export const supportTriageDetail: AgentDetail = {
  ...supportTriageSummary,
  description: "Support Triage reads your **open** helpdesk tickets.",
  versions: [
    {
      id: VERSION_ID,
      version: "0.1.0",
      published_at: "2026-12-01T10:00:00Z",
      build_state: "built",
      cert_state: "not_required",
    },
  ],
  manifest: {
    modes: ["ready_to_use", "configurable"],
    triggers: ["manual"],
    permissions: [
      {
        capability: "llm:fast",
        kind: "llm",
        title: "Use a fast AI model (platform-provided)",
        description: "Sends ticket text to a fast AI model.",
        risk: "low",
        side_effect: false,
      },
      {
        capability: "tool:helpdesk.reply_ticket",
        kind: "tool",
        title: "Reply to helpdesk tickets",
        description: "Posts a reply visible to the customer.",
        risk: "high",
        side_effect: true,
      },
      {
        capability: "tool:helpdesk.list_tickets",
        kind: "tool",
        title: "List helpdesk tickets",
        description: "Reads ticket subjects and statuses.",
        risk: "low",
        side_effect: false,
      },
      {
        capability: "input:ask",
        kind: "input",
        title: "Ask you questions and wait for your answer",
        description: "Asks you before acting.",
        risk: "medium",
        side_effect: false,
      },
    ],
    configuration_schema: configurationSchema,
    ready_to_use_defaults: { max_tickets: 5, tone: "friendly", sign_off: "— The DemoSaaS Team" },
    required_connections: [],
    resources: { cpu: 0.5, memory_mb: 512, active_timeout_s: 600, max_input_wait_s: 86400 },
    pricing: { model: "free", price_cents: 0 },
    default_policy: null,
    input_schema: null,
    result_schema: null,
  },
};

export function makeInstallation(overrides: Partial<Installation> = {}): Installation {
  return {
    id: INSTALLATION_ID,
    agent: { id: AGENT_ID, slug: "support-triage", name: "Support Triage" },
    version: { id: VERSION_ID, version: "0.1.0" },
    mode: "ready_to_use",
    config: { max_tickets: 5, tone: "friendly", sign_off: "— The DemoSaaS Team" },
    approved_permissions: supportTriageDetail.manifest.permissions.map((p) => p.capability),
    policy: null,
    enabled: true,
    sandbox_workspace_id: "ws_1",
    sandbox_url: "http://localhost:8080/sandbox/ui/workspaces/ws_1",
    readiness: { ready: true, missing: [] },
    upgrade_available: null,
    created_at: "2026-12-02T09:00:00Z",
    updated_at: "2026-12-02T09:00:00Z",
    ...overrides,
  };
}

export function makeRunSummary(overrides: Partial<RunSummary> = {}): RunSummary {
  return {
    id: RUN_ID,
    installation_id: INSTALLATION_ID,
    agent: { slug: "support-triage", name: "Support Triage", version: "0.1.0" },
    trigger: "manual",
    state: "running",
    current_attempt: 1,
    created_at: "2026-12-02T10:00:00Z",
    started_at: "2026-12-02T10:00:05Z",
    finished_at: null,
    cost_micros: 1234,
    error: null,
    ...overrides,
  };
}

export function makeRun(overrides: Partial<Run> = {}): Run {
  return {
    ...makeRunSummary(),
    input: null,
    result: null,
    open_input_request_ids: [],
    max_attempts: 3,
    parent_run_id: null,
    active_seconds_used: 0,
    ...overrides,
  };
}

export function makeEvent(
  seq: number,
  type: string,
  payload: Record<string, unknown>,
  source: RunEvent["source"] = "platform",
): RunEvent {
  return {
    seq,
    attempt: 1,
    source,
    type,
    payload,
    occurred_at: `2026-12-02T10:00:${String(seq).padStart(2, "0")}Z`,
  };
}

export const choicesSchema = {
  type: "object",
  "x-ui": "choices",
  required: ["choice"],
  additionalProperties: false,
  properties: {
    choice: { type: "string", enum: ["approve", "reject"] },
    comment: { type: "string", maxLength: 1000 },
  },
};

export function makeInputRequest(overrides: Partial<InputRequest> = {}): InputRequest {
  return {
    id: REQUEST_ID,
    run_id: RUN_ID,
    installation_id: INSTALLATION_ID,
    agent: { slug: "support-triage", name: "Support Triage" },
    kind: "agent",
    key: "replies:abc",
    title: "Approve 3 drafted replies",
    prompt: "Please review the **drafted replies** below.",
    schema: choicesSchema,
    preview: null,
    consequence: null,
    state: "open",
    answer: null,
    created_at: "2026-12-02T10:01:00Z",
    deadline_at: new Date(Date.now() + 3 * 3600 * 1000).toISOString(),
    answered_at: null,
    ...overrides,
  };
}

export function makeVersion(overrides: Partial<VersionDetail> = {}): VersionDetail {
  return {
    id: VERSION_ID,
    agent_slug: "support-triage",
    version: "0.1.0",
    build_state: "built",
    build_error: null,
    build_log_tail: null,
    cert_state: "not_required",
    image_digest: "sha256:abc",
    capabilities: ["llm:fast", "tool:helpdesk.list_tickets"],
    created_at: "2026-12-01T09:00:00Z",
    published_at: "2026-12-01T10:00:00Z",
    certification: null,
    ...overrides,
  };
}

function tool(
  name: string,
  title: string,
  side_effect: boolean,
  risk: ToolDescriptorView["risk"] = side_effect ? "high" : "low",
): ToolDescriptorView {
  return {
    name,
    title,
    description: `${title}.`,
    risk,
    side_effect,
    connector: name.split(".")[0]!,
  };
}

/** `GET /tools` response used by the policy editor and the run timeline. */
export const toolsList: { items: ToolDescriptorView[] } = {
  items: [
    tool("helpdesk.list_tickets", "List helpdesk tickets", false),
    tool("helpdesk.reply_ticket", "Reply to helpdesk tickets", true),
    tool("helpdesk.escalate_ticket", "Escalate helpdesk tickets", true, "medium"),
    tool("stripe.list_charges", "List Stripe charges", false),
    tool("stripe.create_refund", "Refund a Stripe charge", true),
    tool("stripe.finalize_invoice", "Finalize and send an invoice", true),
  ],
};

/** The policy an agent without `default_policy` is installed with (all defaults). */
export const DEFAULT_POLICY = {
  timezone: "UTC",
  spend_cap_cents_per_day: null,
  max_side_effects_per_day: null,
  working_hours: null,
  approval_rules: [],
  blocked_tools: [],
};
