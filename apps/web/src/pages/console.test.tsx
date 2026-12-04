import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";

import { AgentCard } from "../components/AgentCard";
import {
  INSTALLATION_ID,
  RUN_ID,
  makeInstallation,
  makeRun,
  makeRunSummary,
  supportTriageDetail,
  supportTriageSummary,
  toolsList,
  DEFAULT_POLICY,
} from "../test/fixtures";
import { apiError, makeUser, mockApi, renderApp, renderWithProviders } from "../test/utils";

const buyer = { user: makeUser(["buyer"]) };
const empty = { items: [], next_cursor: null };
const base = {
  "GET /api/v1/auth/me": buyer,
  "GET /api/v1/input-requests": empty,
  "GET /api/v1/catalog/categories": {
    items: [{ id: "support", title: "Support", agent_count: 1 }],
  },
};

describe("AgentCard", () => {
  test("shows name, summary, category, modes, pricing and the Unverified badge", async () => {
    renderWithProviders(<AgentCard agent={supportTriageSummary} />);
    const link = await screen.findByRole("link");
    expect(link.getAttribute("href")).toBe("/marketplace/support-triage");
    for (const text of [
      "Support Triage",
      "Support",
      "Ready to use",
      "Configurable",
      "Free",
      "Unverified",
    ]) {
      expect(within(link).getByText(text)).toBeTruthy();
    }
    expect(within(link).queryByText("Installed")).toBeNull();
  });

  test("shows Installed, paid pricing and reliability when certified", async () => {
    renderWithProviders(
      <AgentCard
        agent={{
          ...supportTriageSummary,
          installed: true,
          latest_version: {
            ...supportTriageSummary.latest_version!,
            pricing: { model: "per_run", price_cents: 5 },
          },
          trust: {
            cert_state: "passed",
            pass_k: 0.92,
            pass_1: 0.97,
            asr: 0,
            avg_cost_micros: 12_000,
            scenarios_total: 6,
            certified_at: "2026-12-01T00:00:00Z",
          },
        }}
      />,
    );
    const link = await screen.findByRole("link");
    expect(within(link).getByText("Installed")).toBeTruthy();
    expect(within(link).getByText("$0.05 / run")).toBeTruthy();
    expect(within(link).getByText("Reliability 92%").className).toContain("green");
    expect(within(link).getByText("~$0.0120 per run")).toBeTruthy();
  });
});

describe("marketplace", () => {
  test("debounces search into q and filters by category chip", async () => {
    const mock = mockApi({
      ...base,
      "GET /api/v1/catalog/agents": { items: [supportTriageSummary], next_cursor: null },
    });
    renderApp("/marketplace");
    expect(await screen.findByText("Support Triage")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Search agents"), { target: { value: "sup" } });
    fireEvent.change(screen.getByLabelText("Search agents"), { target: { value: "support" } });
    await waitFor(() =>
      expect(
        mock
          .find("GET", "/api/v1/catalog/agents")
          .some((c) => c.url.searchParams.get("q") === "support"),
      ).toBe(true),
    );
    // The intermediate value never reached the API.
    expect(
      mock.find("GET", "/api/v1/catalog/agents").some((c) => c.url.searchParams.get("q") === "sup"),
    ).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: /Support \(1\)/ }));
    await waitFor(() =>
      expect(
        mock.find("GET", "/api/v1/catalog/agents").at(-1)!.url.searchParams.get("category"),
      ).toBe("support"),
    );
    fireEvent.change(screen.getByLabelText("Mode"), { target: { value: "configurable" } });
    await waitFor(() =>
      expect(mock.find("GET", "/api/v1/catalog/agents").at(-1)!.url.searchParams.get("mode")).toBe(
        "configurable",
      ),
    );
  });
});

describe("agent detail", () => {
  test("groups permissions by risk and explains the modes", async () => {
    mockApi({
      ...base,
      "GET /api/v1/catalog/agents/support-triage": supportTriageDetail,
      "GET /api/v1/installations": empty,
    });
    renderApp("/marketplace/support-triage");
    await screen.findByRole("heading", { name: "Support Triage" });
    const perms = screen.getByRole("region", { name: "Permissions" });
    const text = perms.textContent!;
    expect(text.indexOf("High risk")).toBeLessThan(text.indexOf("Medium risk"));
    expect(text.indexOf("Medium risk")).toBeLessThan(text.indexOf("Low risk"));
    expect(within(perms).getAllByText("can change data")).toHaveLength(1);
    expect(screen.getByText(/Works immediately with a demo sandbox business/)).toBeTruthy();
    expect(screen.getByText("Maximum run time: 10m 00s")).toBeTruthy();
    // Markdown is rendered.
    expect(screen.getByText("open").tagName).toBe("STRONG");
    expect(screen.getByRole("link", { name: "Install" }).getAttribute("href")).toBe(
      "/marketplace/support-triage/install",
    );
  });

  test("an installed agent links to its installation instead of installing", async () => {
    mockApi({
      ...base,
      "GET /api/v1/catalog/agents/support-triage": { ...supportTriageDetail, installed: true },
      "GET /api/v1/installations": { items: [makeInstallation()], next_cursor: null },
    });
    renderApp("/marketplace/support-triage");
    const open = await screen.findByRole("link", { name: "Installed — open" });
    await waitFor(() =>
      expect(open.getAttribute("href")).toBe(`/installations/${INSTALLATION_ID}`),
    );
    expect(screen.queryByRole("link", { name: "Install" })).toBeNull();
  });
});

describe("install wizard", () => {
  function wizardApi(onInstall: (body: unknown) => Response | object) {
    return mockApi({
      ...base,
      "GET /api/v1/catalog/agents/support-triage": supportTriageDetail,
      "POST /api/v1/installations": (call) => onInstall(call.body),
      [`GET /api/v1/installations/${INSTALLATION_ID}`]: makeInstallation(),
      "GET /api/v1/runs": empty,
      "GET /api/v1/installations": empty,
      "GET /api/v1/tools": toolsList,
    });
  }

  test("ready-to-use: mode → permissions → review → install with config {} and all capabilities", async () => {
    const mock = wizardApi(() => new Response(JSON.stringify(makeInstallation()), { status: 201 }));
    const { router } = renderApp("/marketplace/support-triage/install");
    await screen.findByRole("heading", { name: "Install Support Triage" });

    fireEvent.click(screen.getByRole("radio", { name: /Ready to use/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    const next = screen.getByRole("button", { name: "Next" }) as HTMLButtonElement;
    expect(next.disabled).toBe(true);
    fireEvent.click(
      screen.getByRole("checkbox", { name: /I allow Support Triage to do the above/ }),
    );
    fireEvent.click(next);

    // No settings step in ready-to-use mode; the policy step comes next (reply = side effect).
    expect(screen.queryByText("Settings", { selector: "li" })).toBeNull();
    await screen.findByRole("button", { name: "Add rule" });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Install" }));

    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/installations/${INSTALLATION_ID}`),
    );
    expect(mock.find("POST", "/api/v1/installations")[0]!.body).toEqual({
      agent_slug: "support-triage",
      version_id: supportTriageDetail.latest_version!.id,
      mode: "ready_to_use",
      config: {},
      approved_permissions: [
        "llm:fast",
        "tool:helpdesk.reply_ticket",
        "tool:helpdesk.list_tickets",
        "input:ask",
      ],
      policy: DEFAULT_POLICY,
    });
    expect(await screen.findByText("Installed")).toBeTruthy();
  });

  test("configurable: rjsf form with title labels and defaults; server errors map to fields", async () => {
    let calls = 0;
    const mock = wizardApi(() => {
      calls += 1;
      if (calls === 1)
        return apiError(422, "CONFIG_INVALID", "Config does not match the configuration schema", {
          errors: [{ path: "/sign_off", message: "Sign-off contains a forbidden word" }],
        });
      return new Response(JSON.stringify(makeInstallation({ mode: "configurable" })), {
        status: 201,
      });
    });
    const { router } = renderApp("/marketplace/support-triage/install");
    await screen.findByRole("heading", { name: "Install Support Triage" });

    fireEvent.click(screen.getByRole("radio", { name: /Configurable/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("checkbox", { name: /I allow/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    // Labels come from the schema titles; defaults are prefilled.
    const tickets = (await screen.findByLabelText(/Tickets per run/)) as HTMLInputElement;
    expect(tickets.value).toBe("10");
    expect((screen.getByLabelText(/Tone of the replies/) as HTMLSelectElement).value).toBeTruthy();
    expect((screen.getByLabelText(/Sign-off/) as HTMLInputElement).value).toBe("— Support Team");

    // Client-side ajv validation blocks an out-of-range value.
    fireEvent.change(tickets, { target: { value: "500" } });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText(/must be <= 50/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Install" })).toBeNull();

    fireEvent.change(tickets, { target: { value: "20" } });
    fireEvent.change(screen.getByLabelText(/Sign-off/), { target: { value: "Bye" } });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByRole("button", { name: "Add rule" });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(await screen.findByRole("button", { name: "Install" }));

    // CONFIG_INVALID sends the user back to Settings with the message under the field.
    const fieldError = await screen.findByText("Sign-off contains a forbidden word");
    const group = fieldError.closest(".form-group")!;
    expect(within(group as HTMLElement).getByLabelText(/Sign-off/)).toBeTruthy();
    expect(mock.find("POST", "/api/v1/installations")[0]!.body).toMatchObject({
      mode: "configurable",
      config: { max_tickets: 20, tone: "friendly", sign_off: "Bye" },
    });

    fireEvent.change(screen.getByLabelText(/Sign-off/), { target: { value: "Thanks" } });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByRole("button", { name: "Add rule" });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(await screen.findByRole("button", { name: "Install" }));
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/installations/${INSTALLATION_ID}`),
    );
    expect(mock.find("POST", "/api/v1/installations")[1]!.body).toMatchObject({
      config: { max_tickets: 20, tone: "friendly", sign_off: "Thanks" },
    });
  });

  test("single-mode agents skip the mode step", async () => {
    mockApi({
      ...base,
      "GET /api/v1/catalog/agents/support-triage": {
        ...supportTriageDetail,
        manifest: { ...supportTriageDetail.manifest, modes: ["configurable"] },
      },
    });
    renderApp("/marketplace/support-triage/install");
    const steps = await screen.findByRole("navigation", { name: "Install steps" });
    expect(
      within(steps)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["1. Permissions", "2. Settings", "3. Policy", "4. Review"]);
  });
});

describe("installations", () => {
  test("list shows status, last run state, Run now and Open", async () => {
    const mock = mockApi({
      ...base,
      "GET /api/v1/installations": {
        items: [
          makeInstallation(),
          makeInstallation({
            id: "other",
            enabled: false,
            agent: { id: "a2", slug: "echo", name: "Echo" },
          }),
        ],
        next_cursor: null,
      },
      "GET /api/v1/runs": (call) =>
        call.url.searchParams.get("installation_id") === INSTALLATION_ID
          ? { items: [makeRunSummary({ state: "succeeded" })], next_cursor: null }
          : empty,
      "GET /api/v1/catalog/agents/support-triage": supportTriageDetail,
      "GET /api/v1/catalog/agents/echo": apiError(404, "NOT_FOUND"),
      [`POST /api/v1/installations/${INSTALLATION_ID}/runs`]: () =>
        new Response(JSON.stringify(makeRun({ state: "queued" })), { status: 201 }),
      [`GET /api/v1/runs/${RUN_ID}`]: makeRun({ state: "queued" }),
      [`GET /api/v1/runs/${RUN_ID}/events`]: empty,
    });
    const { router } = renderApp("/installations");
    const table = await screen.findByRole("table", { name: "Installations" });
    const rows = within(table).getAllByRole("row");
    expect(rows[1]!.textContent).toContain("Enabled");
    expect(rows[2]!.textContent).toContain("Paused");
    expect(await within(rows[1]!).findByText("Succeeded")).toBeTruthy();
    expect(await within(rows[2]!).findByText("Never run")).toBeTruthy();
    expect(
      (within(rows[2]!).getByRole("button", { name: "Run Echo now" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    expect(
      within(rows[1]!).getByRole("link", { name: "Open Support Triage" }).getAttribute("href"),
    ).toBe(`/installations/${INSTALLATION_ID}`);

    const runNow = within(rows[1]!).getByRole("button", {
      name: "Run Support Triage now",
    }) as HTMLButtonElement;
    await waitFor(() => expect(runNow.disabled).toBe(false));
    fireEvent.click(runNow);
    await waitFor(() => expect(router.state.location.pathname).toBe(`/runs/${RUN_ID}`));
    expect(mock.find("POST", `/api/v1/installations/${INSTALLATION_ID}/runs`)[0]!.body).toEqual({
      input: null,
    });
  });

  test("Run now asks for input first when the manifest has an input_schema", async () => {
    const mock = mockApi({
      ...base,
      [`GET /api/v1/installations/${INSTALLATION_ID}`]: makeInstallation(),
      "GET /api/v1/runs": empty,
      "GET /api/v1/catalog/agents/support-triage": {
        ...supportTriageDetail,
        manifest: {
          ...supportTriageDetail.manifest,
          input_schema: {
            type: "object",
            required: ["ticket_id"],
            properties: { ticket_id: { type: "string", title: "Ticket id" } },
          },
        },
      },
      [`POST /api/v1/installations/${INSTALLATION_ID}/runs`]: () =>
        new Response(JSON.stringify(makeRun()), { status: 201 }),
      [`GET /api/v1/runs/${RUN_ID}`]: makeRun(),
    });
    renderApp(`/installations/${INSTALLATION_ID}`);
    const runNow = (await screen.findByRole("button", {
      name: "Run Support Triage now",
    })) as HTMLButtonElement;
    await waitFor(() => expect(runNow.disabled).toBe(false));
    fireEvent.click(runNow);
    const dialog = await screen.findByRole("dialog", { name: "Run Support Triage" });
    fireEvent.change(within(dialog).getByLabelText(/Ticket id/), { target: { value: "t-1001" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Start run" }));
    await waitFor(() =>
      expect(mock.find("POST", `/api/v1/installations/${INSTALLATION_ID}/runs`)[0]?.body).toEqual({
        input: { ticket_id: "t-1001" },
      }),
    );
  });

  test("page has Overview (sandbox link, recent runs), Runs and Settings tabs", async () => {
    let installation = makeInstallation({
      mode: "configurable",
      config: { max_tickets: 7, tone: "formal", sign_off: "Bye" },
    });
    const mock = mockApi({
      ...base,
      [`GET /api/v1/installations/${INSTALLATION_ID}`]: () => installation,
      [`PATCH /api/v1/installations/${INSTALLATION_ID}`]: (call) => {
        const body = call.body as { config: Record<string, unknown> };
        if (body.config.max_tickets === 3)
          return apiError(422, "CONFIG_INVALID", "bad", {
            errors: [{ path: "/max_tickets", message: "Too few tickets" }],
          });
        installation = { ...installation, config: body.config };
        return installation;
      },
      [`DELETE /api/v1/installations/${INSTALLATION_ID}`]: null,
      "GET /api/v1/installations": empty,
      "GET /api/v1/runs": { items: [makeRunSummary({ state: "failed" })], next_cursor: null },
      "GET /api/v1/catalog/agents/support-triage": supportTriageDetail,
    });
    const { router } = renderApp(`/installations/${INSTALLATION_ID}`);
    const sandbox = await screen.findByRole("link", { name: /Open sandbox/ });
    expect(sandbox.getAttribute("href")).toBe("http://localhost:8080/sandbox/ui/workspaces/ws_1");
    expect(sandbox.getAttribute("target")).toBe("_blank");
    expect(await screen.findByText("Failed")).toBeTruthy();
    expect(mock.find("GET", "/api/v1/runs")[0]!.url.searchParams.get("limit")).toBe("5");

    fireEvent.click(screen.getByRole("tab", { name: "Runs" }));
    await waitFor(() => expect(router.state.location.search).toBe("?tab=runs"));
    expect(await screen.findByRole("table", { name: "Runs of this installation" })).toBeTruthy();

    fireEvent.click(screen.getByRole("tab", { name: "Settings" }));
    expect(await screen.findByText("To change mode, uninstall and install again.")).toBeTruthy();
    const tickets = (await screen.findByLabelText(/Tickets per run/)) as HTMLInputElement;
    expect(tickets.value).toBe("7");
    fireEvent.change(tickets, { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText("Too few tickets")).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/Tickets per run/), { target: { value: "9" } });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText("Settings saved")).toBeTruthy();
    expect(mock.find("PATCH", `/api/v1/installations/${INSTALLATION_ID}`).at(-1)!.body).toEqual({
      config: { max_tickets: 9, tone: "formal", sign_off: "Bye" },
    });

    fireEvent.click(screen.getByRole("button", { name: "Uninstall" }));
    const dialog = await screen.findByRole("dialog", { name: "Uninstall Support Triage?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Uninstall" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/installations"));
    expect(mock.find("DELETE", `/api/v1/installations/${INSTALLATION_ID}`)).toHaveLength(1);
  });
});
