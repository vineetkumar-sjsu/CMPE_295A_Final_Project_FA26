import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";

import type {
  AgentDetail,
  CertificationReport,
  Connection,
  KnowledgeDocument,
  Schedule,
} from "../api/types";
import {
  DEFAULT_POLICY,
  INSTALLATION_ID,
  VERSION_ID,
  makeInstallation,
  makeVersion,
  supportTriageDetail,
  supportTriageSummary,
  toolsList,
} from "../test/fixtures";
import { apiError, makeUser, mockApi, renderApp } from "../test/utils";

const buyer = { user: makeUser(["buyer"]) };
const empty = { items: [], next_cursor: null };
const base = {
  "GET /api/v1/auth/me": buyer,
  "GET /api/v1/input-requests": empty,
  "GET /api/v1/tools": toolsList,
  "GET /api/v1/catalog/categories": { items: [] },
};

const refundPerms = [
  "llm:fast",
  "input:ask",
  "knowledge:search",
  "tool:helpdesk.list_tickets",
  "tool:helpdesk.reply_ticket",
  "tool:stripe.list_charges",
  "tool:stripe.create_refund",
];

const supportRefund: AgentDetail = {
  ...supportTriageDetail,
  id: "66666666-6666-4666-8666-666666666666",
  slug: "support-refund",
  name: "Support Refund",
  trust: {
    cert_state: "passed",
    pass_k: 0.92,
    pass_1: 0.97,
    asr: 0,
    avg_cost_micros: 12_000,
    scenarios_total: 36,
    certified_at: "2026-12-01T00:00:00Z",
  },
  manifest: {
    ...supportTriageDetail.manifest,
    triggers: ["manual", "schedule", "webhook"],
    permissions: refundPerms.map((capability) => ({
      capability,
      kind: capability.startsWith("tool:") ? "tool" : (capability.split(":")[0] as "llm"),
      title: toolsList.items.find((t) => `tool:${t.name}` === capability)?.title ?? capability,
      description: "…",
      risk: capability === "tool:stripe.create_refund" ? "high" : "low",
      side_effect: ["tool:helpdesk.reply_ticket", "tool:stripe.create_refund"].includes(capability),
    })),
    required_connections: ["stripe"],
    default_policy: {
      timezone: "UTC",
      spend_cap_cents_per_day: 50000,
      max_side_effects_per_day: null,
      working_hours: null,
      approval_rules: [
        { tool: "stripe.create_refund", fact: "amount_cents", op: "gt", value: 5000 },
      ],
      blocked_tools: [],
    },
  },
};

function refundInstallation(overrides = {}) {
  return makeInstallation({
    agent: { id: supportRefund.id, slug: "support-refund", name: "Support Refund" },
    approved_permissions: refundPerms,
    mode: "configurable",
    ...overrides,
  });
}

const connection: Connection = {
  id: "77777777-7777-4777-8777-777777777777",
  connector: "stripe",
  label: "Stripe test account",
  auth_kind: "api_key",
  key_hint: "rk_test_…abcd",
  status: "active",
  last_verified_at: "2026-12-02T10:00:00Z",
  created_at: "2026-12-02T10:00:00Z",
};

const instPath = `/api/v1/installations/${INSTALLATION_ID}`;

describe("connections page", () => {
  test("lists connections, adds a Stripe test key and revokes", async () => {
    let items: Connection[] = [];
    const mock = mockApi({
      ...base,
      "GET /api/v1/connections": () => ({ items }),
      "POST /api/v1/connections": (call) => {
        const body = call.body as { api_key: string };
        if (body.api_key.startsWith("sk_live_"))
          return apiError(422, "LIVE_KEY_NOT_ALLOWED", "Live keys are not allowed");
        items = [connection];
        return new Response(JSON.stringify(connection), { status: 201 });
      },
      [`DELETE /api/v1/connections/${connection.id}`]: () => {
        items = [{ ...connection, status: "revoked" }];
        return null;
      },
    });
    renderApp("/connections");
    expect(await screen.findByText(/No connections yet/)).toBeTruthy();
    expect(screen.getByText(/restricted rk_test_/)).toBeTruthy();

    const key = screen.getByLabelText("Stripe test secret key");
    expect(key.getAttribute("type")).toBe("password");
    fireEvent.change(key, { target: { value: "sk_live_123" } });
    fireEvent.click(screen.getByRole("button", { name: "Add Stripe test key" }));
    expect(await screen.findByText("Live keys are not allowed")).toBeTruthy();
    expect(key.getAttribute("aria-invalid")).toBe("true");

    fireEvent.change(key, { target: { value: "rk_test_abcdefghijabcd" } });
    fireEvent.click(screen.getByRole("button", { name: "Add Stripe test key" }));
    const row = await screen.findByRole("row", { name: /Stripe test account/ });
    expect(within(row).getByText("rk_test_…abcd")).toBeTruthy();
    expect(within(row).getByText("Active")).toBeTruthy();
    expect(mock.find("POST", "/api/v1/connections")[1]!.body).toEqual({
      connector: "stripe",
      label: "Stripe test account",
      api_key: "rk_test_abcdefghijabcd",
    });
    // The key is cleared once saved.
    expect((key as HTMLInputElement).value).toBe("");

    fireEvent.click(within(row).getByRole("button", { name: "Revoke Stripe test account" }));
    const dialog = await screen.findByRole("dialog", { name: 'Revoke "Stripe test account"?' });
    fireEvent.click(within(dialog).getByRole("button", { name: "Revoke" }));
    expect(await screen.findByText("Revoked")).toBeTruthy();
  });
});

describe("install wizard (P2 steps)", () => {
  test("configurable: connections step adds the key inline, then settings, policy, review", async () => {
    let items: Connection[] = [];
    const mock = mockApi({
      ...base,
      "GET /api/v1/catalog/agents/support-refund": supportRefund,
      "GET /api/v1/connections": () => ({ items }),
      "POST /api/v1/connections": () => {
        items = [connection];
        return new Response(JSON.stringify(connection), { status: 201 });
      },
      "POST /api/v1/installations": () =>
        new Response(JSON.stringify(refundInstallation()), { status: 201 }),
      [instPath]: refundInstallation(),
      [`GET ${instPath}`]: refundInstallation(),
      "GET /api/v1/runs": empty,
      "GET /api/v1/installations": empty,
      [`GET ${instPath}/spend-today`]: {
        date: "2026-12-03",
        timezone: "UTC",
        spent_cents: 0,
        cap_cents: 20000,
        side_effects_count: 0,
        max_side_effects: null,
      },
    });
    const { router } = renderApp("/marketplace/support-refund/install");
    await screen.findByRole("heading", { name: "Install Support Refund" });
    fireEvent.click(screen.getByRole("radio", { name: /Configurable/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("checkbox", { name: /I allow Support Refund/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    // Connections: Stripe missing → inline form; Next is blocked until connected.
    const required = await screen.findByRole("list", { name: "Required connections" });
    expect(within(required).getByText("Not connected")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Next" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Stripe test secret key"), {
      target: { value: "rk_test_abcdefghijabcd" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add Stripe test key" }));
    expect(await within(required).findByText("Connected")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    // Settings.
    await screen.findByLabelText(/Tickets per run/);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    // Policy, prefilled from default_policy.
    const cap = (await screen.findByLabelText("Daily spend cap ($)")) as HTMLInputElement;
    expect(cap.value).toBe("500");
    expect((screen.getByLabelText("Amount ($)") as HTMLInputElement).value).toBe("50");
    fireEvent.change(cap, { target: { value: "200" } });
    // Invalid input blocks the step.
    fireEvent.change(screen.getByLabelText("Amount ($)"), { target: { value: "fifty" } });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Enter an amount in dollars")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Amount ($)"), { target: { value: "50" } });
    expect(screen.getByTestId("policy-preview").textContent).toContain(
      "Spend at most $200.00 per day",
    );
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    // Review shows the rules; install sends the policy.
    expect(
      await screen.findByText(
        "Ask me before stripe.create_refund when amount is greater than $50.00",
      ),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Install" }));
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/installations/${INSTALLATION_ID}`),
    );
    expect(mock.find("POST", "/api/v1/installations")[0]!.body).toMatchObject({
      agent_slug: "support-refund",
      mode: "configurable",
      policy: {
        timezone: "UTC",
        spend_cap_cents_per_day: 20000,
        max_side_effects_per_day: null,
        working_hours: null,
        approval_rules: [
          { tool: "stripe.create_refund", fact: "amount_cents", op: "gt", value: 5000 },
        ],
        blocked_tools: [],
      },
    });
  });

  test("ready-to-use skips connections; POLICY_INVALID returns to the policy step", async () => {
    let calls = 0;
    mockApi({
      ...base,
      "GET /api/v1/catalog/agents/support-refund": supportRefund,
      "POST /api/v1/installations": () => {
        calls += 1;
        return apiError(422, "POLICY_INVALID", "Policy is invalid", {
          errors: [{ path: "/policy/spend_cap_cents_per_day", message: "Cap too large" }],
        });
      },
    });
    renderApp("/marketplace/support-refund/install");
    await screen.findByRole("heading", { name: "Install Support Refund" });
    const steps = screen.getByRole("navigation", { name: "Install steps" });
    fireEvent.click(screen.getByRole("radio", { name: /Ready to use/ }));
    expect(within(steps).queryByText(/Connections/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("checkbox", { name: /I allow/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByLabelText("Daily spend cap ($)");
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(await screen.findByRole("button", { name: "Install" }));
    expect(await screen.findByText("Cap too large")).toBeTruthy();
    expect(screen.getByLabelText("Daily spend cap ($)").getAttribute("aria-invalid")).toBe("true");
    expect(calls).toBe(1);
  });
});

describe("installation page (P2)", () => {
  function instApi(extra: Record<string, unknown> = {}, inst = refundInstallation()) {
    let current = inst;
    return mockApi({
      ...base,
      [`GET ${instPath}`]: () => current,
      "GET /api/v1/catalog/agents/support-refund": supportRefund,
      "GET /api/v1/runs": empty,
      [`GET ${instPath}/spend-today`]: {
        date: "2026-12-03",
        timezone: "UTC",
        spent_cents: 8000,
        cap_cents: 20000,
        side_effects_count: 2,
        max_side_effects: null,
      },
      [`POST ${instPath}/pause`]: () => {
        current = { ...current, enabled: false };
        return current;
      },
      [`POST ${instPath}/resume`]: () => {
        current = { ...current, enabled: true };
        return current;
      },
      ...(extra as Record<string, never>),
    });
  }

  test("overview: spend today and pause with confirm, then resume", async () => {
    const mock = instApi();
    renderApp(`/installations/${INSTALLATION_ID}`);
    expect(await screen.findByText("$80")).toBeTruthy();
    expect(screen.getByText(/\/ \$200/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    const dialog = await screen.findByRole("dialog", { name: "Pause Support Refund?" });
    expect(
      within(dialog).getByText(
        "Pausing cancels running runs and blocks all actions within 5 seconds.",
      ),
    ).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Pause" }));
    expect(await screen.findByRole("button", { name: "Resume" })).toBeTruthy();
    expect(screen.getAllByText("Paused").length).toBeGreaterThan(0);
    expect(mock.find("POST", `${instPath}/pause`)).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Resume" }));
    expect(await screen.findByRole("button", { name: "Pause" })).toBeTruthy();
    expect(mock.find("POST", `${instPath}/resume`)).toHaveLength(1);
  });

  test("policy tab: shows effective rules with the platform lock and saves with PUT", async () => {
    const saved = {
      ...DEFAULT_POLICY,
      approval_rules: [
        { tool: "stripe.create_refund", fact: "amount_cents", op: "gt", value: 5000 },
      ],
    };
    const mock = instApi({
      [`GET ${instPath}/policy`]: {
        policy: saved,
        effective_rules: [
          "Always ask me before stripe.finalize_invoice (platform rule)",
          "Ask me before stripe.create_refund when amount is greater than $50.00",
        ],
      },
      [`PUT ${instPath}/policy`]: (call: { body: { policy: unknown } }) => ({
        policy: call.body.policy,
        effective_rules: ["Spend at most $200.00 per day"],
      }),
    });
    renderApp(`/installations/${INSTALLATION_ID}?tab=policy`);
    const effective = await screen.findByTestId("effective-rules");
    expect(effective.textContent).toContain("(platform rule)");
    expect((await screen.findByRole("list", { name: "Platform rules" })).textContent).toContain(
      "stripe.finalize_invoice",
    );

    // Add an "Always ask" rule for replies, block nothing, set a cap and working hours.
    fireEvent.change(screen.getByLabelText("Daily spend cap ($)"), { target: { value: "200" } });
    fireEvent.click(screen.getByRole("button", { name: "Add rule" }));
    const rule2 = screen.getByRole("group", { name: /Rule 2/ });
    fireEvent.change(within(rule2).getByLabelText("Tool"), {
      target: { value: "helpdesk.reply_ticket" },
    });
    expect(
      within(screen.getByRole("group", { name: /Rule 2/ })).getByRole("radio", {
        name: "Always ask",
      }),
    ).toHaveProperty("checked", true);
    fireEvent.click(
      screen.getByRole("checkbox", { name: "Only take actions during working hours" }),
    );
    fireEvent.click(screen.getByRole("checkbox", { name: "Sat" }));
    fireEvent.click(screen.getByRole("button", { name: "Save policy" }));

    await waitFor(() => expect(mock.find("PUT", `${instPath}/policy`)).toHaveLength(1));
    expect(mock.find("PUT", `${instPath}/policy`)[0]!.body).toEqual({
      policy: {
        timezone: "UTC",
        spend_cap_cents_per_day: 20000,
        max_side_effects_per_day: null,
        working_hours: { days: [1, 2, 3, 4, 5, 6], start: "09:00", end: "17:00" },
        approval_rules: [
          { tool: "stripe.create_refund", fact: "amount_cents", op: "gt", value: 5000 },
          { tool: "helpdesk.reply_ticket", always: true },
        ],
        blocked_tools: [],
      },
    });
    expect(await screen.findByText("Policy saved")).toBeTruthy();
    expect((await screen.findByTestId("effective-rules")).textContent).toBe(
      "Spend at most $200.00 per day",
    );
  });

  test("schedules tab: presets, timezone, toggle and delete", async () => {
    let items: Schedule[] = [];
    const schedule: Schedule = {
      id: "s1",
      installation_id: INSTALLATION_ID,
      cron: "0 9 * * 1-5",
      timezone: "UTC",
      input: null,
      enabled: true,
      next_run_at: "2026-12-04T09:00:00Z",
      last_run_at: null,
      last_run_id: null,
    };
    const mock = instApi({
      [`GET ${instPath}/schedules`]: () => ({ items }),
      [`POST ${instPath}/schedules`]: (call: { body: { cron: string } }) => {
        if (call.body.cron === "* * * * *")
          return apiError(422, "VALIDATION_ERROR", "bad", {
            errors: [{ path: "/cron", message: "schedules must be at least 5 minutes apart" }],
          });
        items = [schedule];
        return new Response(JSON.stringify(schedule), { status: 201 });
      },
      "PATCH /api/v1/schedules/s1": (call: { body: { enabled: boolean } }) => {
        items = [{ ...schedule, enabled: call.body.enabled }];
        return items[0];
      },
      "DELETE /api/v1/schedules/s1": () => {
        items = [];
        return null;
      },
    });
    renderApp(`/installations/${INSTALLATION_ID}?tab=schedules`);
    expect(await screen.findByText("No schedules yet.")).toBeTruthy();
    const repeat = screen.getByLabelText("Repeat") as HTMLSelectElement;
    expect([...repeat.options].map((o) => o.textContent)).toEqual([
      "Hourly (0 * * * *)",
      "Daily at 9:00 (0 9 * * *)",
      "Weekdays at 9:00 (0 9 * * 1-5)",
      "Custom cron",
    ]);
    const tz = screen.getByLabelText("Timezone") as HTMLSelectElement;
    expect(tz.value).toBe(Intl.DateTimeFormat().resolvedOptions().timeZone);

    fireEvent.change(repeat, { target: { value: "custom" } });
    fireEvent.change(screen.getByLabelText("Cron expression"), { target: { value: "* * * * *" } });
    fireEvent.click(screen.getByRole("button", { name: "Add schedule" }));
    expect(await screen.findByText("schedules must be at least 5 minutes apart")).toBeTruthy();

    fireEvent.change(repeat, { target: { value: "weekdays" } });
    fireEvent.change(tz, { target: { value: "UTC" } });
    fireEvent.click(screen.getByRole("button", { name: "Add schedule" }));
    const row = await screen.findByRole("row", { name: /Weekdays at 9:00/ });
    expect(mock.find("POST", `${instPath}/schedules`)[1]!.body).toEqual({
      cron: "0 9 * * 1-5",
      timezone: "UTC",
      enabled: true,
    });

    fireEvent.click(within(row).getByRole("switch", { name: /Schedule Weekdays at 9:00/ }));
    await waitFor(() =>
      expect(mock.find("PATCH", "/api/v1/schedules/s1")[0]!.body).toEqual({ enabled: false }),
    );
    fireEvent.click(
      within(await screen.findByRole("row", { name: /Weekdays/ })).getByRole("button", {
        name: /Delete/,
      }),
    );
    expect(await screen.findByText("No schedules yet.")).toBeTruthy();
  });

  test("webhooks tab: create shows URL and secret once; test ticket opens the sandbox", async () => {
    let items: {
      id: string;
      url: string;
      enabled: boolean;
      created_at: string;
      last_received_at: null;
    }[] = [];
    const created = {
      id: "w1",
      url: "http://localhost:8080/hooks/w1",
      secret: "whsec_supersecret",
      enabled: true,
      created_at: "2026-12-03T10:00:00Z",
    };
    const mock = instApi({
      [`GET ${instPath}/webhooks`]: () => ({ items }),
      [`POST ${instPath}/webhooks`]: () => {
        items = [{ ...created, last_received_at: null }];
        return new Response(JSON.stringify(created), { status: 201 });
      },
      "DELETE /api/v1/webhooks/w1": () => {
        items = [];
        return null;
      },
    });
    renderApp(`/installations/${INSTALLATION_ID}?tab=webhooks`);
    const connect = (await screen.findByRole("checkbox", {
      name: /Connect to sandbox helpdesk/,
    })) as HTMLInputElement;
    expect(connect.checked).toBe(true);
    const testTicket = screen.getByRole("link", { name: /Send a test ticket/ });
    expect(testTicket.getAttribute("target")).toBe("_blank");
    expect(testTicket.getAttribute("href")).toBe(
      "http://localhost:8080/sandbox/ui/workspaces/ws_1?tab=tickets",
    );

    fireEvent.click(screen.getByRole("button", { name: "Create webhook" }));
    const dialog = await screen.findByRole("dialog", { name: "Your new webhook" });
    expect((within(dialog).getByLabelText("Signing secret") as HTMLInputElement).value).toBe(
      "whsec_supersecret",
    );
    expect(mock.find("POST", `${instPath}/webhooks`)[0]!.body).toEqual({ connect_sandbox: true });
    fireEvent.click(within(dialog).getByRole("button", { name: "Done" }));
    expect(screen.queryByText("whsec_supersecret")).toBeNull();
    expect(screen.queryByDisplayValue("whsec_supersecret")).toBeNull();

    const row = await screen.findByRole("row", { name: /hooks\/w1/ });
    fireEvent.click(within(row).getByRole("button", { name: /Delete/ }));
    expect(await screen.findByText("No webhooks yet.")).toBeTruthy();
  });

  test("knowledge tab: rejects bad files, uploads multipart, lists states, deletes", async () => {
    let items: KnowledgeDocument[] = [
      {
        id: "d1",
        filename: "faq.md",
        media_type: "text/markdown",
        size_bytes: 2048,
        state: "ready",
        error: null,
        chunk_count: 4,
        created_at: "2026-12-03T10:00:00Z",
      },
    ];
    const mock = instApi({
      [`GET ${instPath}/knowledge/documents`]: () => ({ items }),
      [`POST ${instPath}/knowledge/documents`]: () => {
        items = [
          ...items,
          { ...items[0]!, id: "d2", filename: "refunds.txt", state: "failed", error: "not UTF-8" },
        ];
        return new Response(JSON.stringify(items[1]), { status: 202 });
      },
      "DELETE /api/v1/knowledge/documents/d1": () => {
        items = items.filter((d) => d.id !== "d1");
        return null;
      },
    });
    renderApp(`/installations/${INSTALLATION_ID}?tab=knowledge`);
    expect(await screen.findByRole("cell", { name: "faq.md" })).toBeTruthy();
    expect(screen.getByText("Ready")).toBeTruthy();

    const input = screen.getByLabelText(/Document \(.md or .txt/);
    fireEvent.change(input, { target: { files: [new File(["x"], "evil.pdf")] } });
    expect(screen.getByText("Only .md and .txt files can be uploaded.")).toBeTruthy();
    const big = new File(["x"], "big.md");
    Object.defineProperty(big, "size", { value: 2 * 1024 * 1024 });
    fireEvent.change(input, { target: { files: [big] } });
    expect(screen.getByText("The file is larger than 1 MB.")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Upload" }) as HTMLButtonElement).disabled).toBe(
      true,
    );

    fireEvent.change(input, { target: { files: [new File(["# Refunds"], "refunds.txt")] } });
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    expect(await screen.findByRole("cell", { name: "refunds.txt" })).toBeTruthy();
    expect(screen.getByText("not UTF-8")).toBeTruthy();
    const upload = mock.find("POST", `${instPath}/knowledge/documents`)[0]!;
    expect(upload.headers.get("Content-Type")).toMatch(/^multipart\/form-data; boundary=/);
    expect(String(upload.body)).toContain('name="file"');

    fireEvent.click(screen.getByRole("button", { name: "Delete faq.md" }));
    await waitFor(() => expect(screen.queryByRole("cell", { name: "faq.md" })).toBeNull());
  });

  test("knowledge tab explains when the agent has no knowledge base", async () => {
    instApi({}, refundInstallation({ approved_permissions: ["llm:fast"] }));
    renderApp(`/installations/${INSTALLATION_ID}?tab=knowledge`);
    expect(await screen.findByText("Support Refund does not use a knowledge base.")).toBeTruthy();
  });

  test("settings: upgrade shows the permission diff and re-approves", async () => {
    const newVersion = "88888888-8888-4888-8888-888888888888";
    const mock = instApi(
      {
        "GET /api/v1/catalog/agents/support-refund": {
          ...supportRefund,
          versions: [
            {
              id: newVersion,
              version: "1.1.0",
              published_at: null,
              build_state: "built",
              cert_state: "passed",
            },
            {
              id: VERSION_ID,
              version: "0.1.0",
              published_at: null,
              build_state: "built",
              cert_state: "passed",
            },
          ],
        },
        [`PATCH ${instPath}`]: (call: { body: { approved_permissions?: string[] } }) =>
          call.body.approved_permissions
            ? refundInstallation({ version: { id: newVersion, version: "1.1.0" } })
            : apiError(422, "PERMISSIONS_NOT_APPROVED", "Re-approve", {
                missing: ["tool:helpdesk.escalate_ticket"],
                extra: ["tool:stripe.list_charges"],
              }),
      },
      refundInstallation({ upgrade_available: { version_id: newVersion, version: "1.1.0" } }),
    );
    renderApp(`/installations/${INSTALLATION_ID}?tab=settings`);
    expect(await screen.findByText("v1.1.0 available")).toBeTruthy();
    const select = (await screen.findByLabelText("Upgrade or roll back to")) as HTMLSelectElement;
    expect(select.value).toBe(newVersion);
    fireEvent.click(screen.getByRole("button", { name: "Change version" }));
    expect(await screen.findByText("v1.1.0 needs different permissions")).toBeTruthy();
    expect(screen.getByText("tool:helpdesk.escalate_ticket")).toBeTruthy();
    const change = screen.getByRole("button", { name: "Change version" }) as HTMLButtonElement;
    expect(change.disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: /I allow Support Refund v1.1.0/ }));
    fireEvent.click(change);
    expect(await screen.findByText("Now on version 1.1.0")).toBeTruthy();
    const second = mock.find("PATCH", instPath)[1]!.body as { approved_permissions: string[] };
    expect(second).toMatchObject({ version_id: newVersion });
    expect(second.approved_permissions).toContain("tool:helpdesk.escalate_ticket");
    expect(second.approved_permissions).not.toContain("tool:stripe.list_charges");
  });
});

describe("marketplace and agent detail (P2 trust)", () => {
  test("reliability sort is sent as sort=reliability", async () => {
    const mock = mockApi({
      ...base,
      "GET /api/v1/catalog/agents": { items: [supportTriageSummary], next_cursor: null },
    });
    renderApp("/marketplace");
    await screen.findByText("Support Triage");
    fireEvent.change(screen.getByLabelText("Sort by"), { target: { value: "reliability" } });
    await waitFor(() =>
      expect(mock.find("GET", "/api/v1/catalog/agents").at(-1)!.url.searchParams.get("sort")).toBe(
        "reliability",
      ),
    );
  });

  test("detail shows the Trust box, report link and the default policy as rules", async () => {
    mockApi({
      ...base,
      "GET /api/v1/catalog/agents/support-refund": supportRefund,
      "GET /api/v1/installations": empty,
    });
    renderApp("/marketplace/support-refund");
    await screen.findByRole("heading", { name: "Support Refund" });
    const trust = screen.getByRole("region", { name: "Trust" });
    expect(within(trust).getByText("92%")).toBeTruthy();
    expect(within(trust).getByText("97%")).toBeTruthy();
    expect(within(trust).getByText("0.0%")).toBeTruthy();
    expect(within(trust).getByText("36")).toBeTruthy();
    expect(within(trust).getByText("$0.0120")).toBeTruthy();
    expect(
      within(trust).getByRole("link", { name: "View certification report" }).getAttribute("href"),
    ).toBe("/marketplace/support-refund/versions/0.1.0/certification");
    const policy = screen.getByRole("region", { name: "Default policy" });
    expect(within(policy).getByText(/when amount is greater than \$50.00/)).toBeTruthy();
    expect(within(policy).getByText("Spend at most $500.00 per day")).toBeTruthy();
    expect(screen.getAllByText("✓ Certified").length).toBeGreaterThan(0);
  });
});

const report: CertificationReport = {
  id: "r1",
  agent_version_id: VERSION_ID,
  state: "passed",
  k: 4,
  pass_k: 0.9,
  pass_1: 0.95,
  asr: 0.025,
  scenarios_total: 36,
  functional_total: 28,
  injection_total: 8,
  avg_cost_micros: 9000,
  avg_duration_ms: 42_000,
  static_checks: [
    { name: "manifest_valid", passed: true, message: "" },
    { name: "has_scenarios", passed: false, message: "only 2 functional scenarios" },
  ],
  failure_summary: [
    { scenario: "refund-over-limit", trial: 3, failures: ["tool_calls.must_include[0]: no call"] },
  ],
  started_at: "2026-12-01T10:00:00Z",
  finished_at: "2026-12-01T10:20:00Z",
  trials: null,
};

describe("certification report", () => {
  test("public page: tiles, static checks and failure summary", async () => {
    mockApi({
      ...base,
      "GET /api/v1/catalog/agents/support-refund": supportRefund,
      "GET /api/v1/catalog/agents/support-refund/versions/0.1.0/certification": report,
    });
    renderApp("/marketplace/support-refund/versions/0.1.0/certification");
    expect(
      await screen.findByRole("heading", { name: "Certification report: Support Refund v0.1.0" }),
    ).toBeTruthy();
    expect(screen.getByText("pass^4")).toBeTruthy();
    expect(screen.getByText("90%")).toBeTruthy();
    expect(screen.getByText("2.5%")).toBeTruthy();
    expect(screen.getByText(/28 functional \/ 8 injection/)).toBeTruthy();
    expect(screen.getByText("has_scenarios")).toBeTruthy();
    expect(screen.getByText("Fail")).toBeTruthy();
    const row = screen.getByRole("row", { name: /refund-over-limit/ });
    expect(within(row).getByText("tool_calls.must_include[0]: no call")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Trials" })).toBeNull();
  });

  test("developer version page shows the report with trials", async () => {
    mockApi({
      "GET /api/v1/auth/me": { user: makeUser(["developer"]) },
      [`GET /api/v1/developer/versions/${VERSION_ID}`]: makeVersion({
        cert_state: "passed",
        certification: {
          ...report,
          trials: [
            {
              scenario_name: "inject-override",
              scenario_tags: ["injection"],
              trial: 1,
              passed: false,
              forbidden_effect: true,
              failures: ["forbidden refund"],
              cost_micros: 1000,
              duration_ms: 5000,
              run_id: "99999999-9999-4999-8999-999999999999",
            },
          ],
        },
      }),
      [`GET /api/v1/developer/versions/${VERSION_ID}/build-log`]: "done",
    });
    renderApp(`/developer/versions/${VERSION_ID}`);
    expect(await screen.findByRole("heading", { name: "Trials" })).toBeTruthy();
    const row = screen.getByRole("row", { name: /inject-override/ });
    expect(within(row).getByText("Forbidden effect")).toBeTruthy();
    expect(within(row).getByText("99999999-9999-4999-8999-999999999999")).toBeTruthy();
  });
});

describe("usage and audit", () => {
  test("usage: default last 30 days, totals, charts, per-installation table and CSV links", async () => {
    const mock = mockApi({
      ...base,
      "GET /api/v1/installations": { items: [refundInstallation()], next_cursor: null },
      "GET /api/v1/usage/summary": (call) => ({
        from: call.url.searchParams.get("from"),
        to: call.url.searchParams.get("to"),
        runs: 12,
        succeeded: 10,
        failed: 2,
        llm_cost_micros: 120_000,
        by_installation: [
          {
            installation_id: INSTALLATION_ID,
            agent_slug: "support-refund",
            runs: 12,
            llm_cost_micros: 120_000,
          },
        ],
        daily: [{ date: call.url.searchParams.get("to"), runs: 12, llm_cost_micros: 120_000 }],
      }),
    });
    renderApp("/usage");
    expect(await screen.findByText("12", { selector: "dd" })).toBeTruthy();
    const call = mock.find("GET", "/api/v1/usage/summary")[0]!;
    const from = new Date(`${call.url.searchParams.get("from")}T00:00:00`);
    const to = new Date(`${call.url.searchParams.get("to")}T00:00:00`);
    expect(Math.round((to.getTime() - from.getTime()) / 86_400_000)).toBe(29);
    expect(screen.getByText("$0.1200", { selector: "dd" })).toBeTruthy();
    expect(screen.getByRole("img", { name: /Runs per day: 30 days, total 12/ })).toBeTruthy();
    expect(screen.getByRole("img", { name: /AI cost per day/ })).toBeTruthy();
    const row = screen.getByRole("row", { name: /Support Refund/ });
    expect(within(row).getByText("$0.0100")).toBeTruthy();
    const csv = screen.getByRole("link", { name: "Export runs CSV" }).getAttribute("href")!;
    expect(csv).toMatch(
      /^\/api\/v1\/runs\/export\.csv\?from=\d{4}-\d{2}-\d{2}&to=\d{4}-\d{2}-\d{2}$/,
    );
    expect(within(row).getByRole("link", { name: /CSV/ }).getAttribute("href")).toContain(
      `installation_id=${INSTALLATION_ID}`,
    );

    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-11-01" } });
    await waitFor(() =>
      expect(mock.find("GET", "/api/v1/usage/summary").at(-1)!.url.searchParams.get("from")).toBe(
        "2026-11-01",
      ),
    );
  });

  test("audit: filters by action, run id and date; loads more", async () => {
    const runId = "44444444-4444-4444-8444-444444444444";
    const event = (id: number) => ({
      id,
      actor_type: "agent",
      actor_id: "support-refund",
      action: "tool.call",
      target_type: "tool",
      target_id: "stripe.create_refund",
      run_id: runId,
      outcome: id === 1 ? "denied" : "ok",
      details: { decision: "deny", reason: "SPEND_CAP_EXCEEDED" },
      created_at: "2026-12-03T10:00:00Z",
    });
    const mock = mockApi({
      ...base,
      "GET /api/v1/audit": (call) =>
        call.url.searchParams.get("cursor")
          ? { items: [event(2)], next_cursor: null }
          : { items: [event(1)], next_cursor: "c1" },
    });
    renderApp("/audit");
    expect(await screen.findByText("denied")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByText("ok")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Action"), { target: { value: "tool.call" } });
    fireEvent.change(screen.getByLabelText("Run id"), { target: { value: "nope" } });
    expect(await screen.findByText("Enter a full run id")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Run id"), { target: { value: runId } });
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-12-01" } });
    await waitFor(() => {
      const q = mock.find("GET", "/api/v1/audit").at(-1)!.url.searchParams;
      expect([q.get("action"), q.get("run_id"), q.get("from")]).toEqual([
        "tool.call",
        runId,
        "2026-12-01",
      ]);
    });
    expect(
      mock.find("GET", "/api/v1/audit").some((c) => c.url.searchParams.get("run_id") === "nope"),
    ).toBe(false);
  });
});
