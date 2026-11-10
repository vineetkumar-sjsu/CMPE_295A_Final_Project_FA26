import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import type { ApiToken, DeveloperAgent } from "../api/types";
import { DEV_POLL_MS } from "../features/developer/hooks";
import { VERSION_ID, makeVersion } from "../test/fixtures";
import { apiError, makeUser, mockApi, renderApp } from "../test/utils";

const me = { user: makeUser(["developer"]) };

function devAgent(overrides: Partial<DeveloperAgent> = {}): DeveloperAgent {
  return {
    id: "a1",
    slug: "support-triage",
    name: "Support Triage",
    listed: true,
    latest_version: { id: VERSION_ID, version: "0.1.0" },
    versions: [
      {
        id: "v2",
        version: "0.2.0",
        build_state: "building",
        cert_state: "not_required",
        created_at: "2026-12-02T10:00:00Z",
      },
      {
        id: VERSION_ID,
        version: "0.1.0",
        build_state: "built",
        cert_state: "not_required",
        created_at: "2026-12-01T10:00:00Z",
      },
    ],
    ...overrides,
  };
}

describe("developer agents", () => {
  test("lists agents with latest version, build state and a listed toggle", async () => {
    let listed = true;
    const mock = mockApi({
      "GET /api/v1/auth/me": me,
      "GET /api/v1/developer/agents": () => ({ items: [devAgent({ listed })], next_cursor: null }),
      "POST /api/v1/developer/agents/support-triage/listing": (call) => {
        listed = (call.body as { listed: boolean }).listed;
        return { listed };
      },
    });
    renderApp("/developer");
    const table = await screen.findByRole("table", { name: "My agents" });
    const row = within(table).getAllByRole("row")[1]!;
    expect(within(row).getByRole("link", { name: "support-triage" }).getAttribute("href")).toBe(
      "/developer/agents/support-triage",
    );
    expect(within(row).getByRole("link", { name: "v0.1.0" }).getAttribute("href")).toBe(
      `/developer/versions/${VERSION_ID}`,
    );
    expect(within(row).getByText("Building")).toBeTruthy();

    const toggle = within(row).getByRole("switch", {
      name: /Listed in the marketplace/,
    }) as HTMLInputElement;
    expect(toggle.checked).toBe(true);
    fireEvent.click(toggle);
    await waitFor(() =>
      expect(mock.find("POST", "/api/v1/developer/agents/support-triage/listing")[0]?.body).toEqual(
        {
          listed: false,
        },
      ),
    );
    await waitFor(() =>
      expect((within(row).getByRole("switch") as HTMLInputElement).checked).toBe(false),
    );
    expect(screen.getByText(/agentmkt publish/)).toBeTruthy();
  });

  test("listing errors are shown", async () => {
    mockApi({
      "GET /api/v1/auth/me": me,
      "GET /api/v1/developer/agents": { items: [devAgent({ listed: false })], next_cursor: null },
      "POST /api/v1/developer/agents/support-triage/listing": apiError(
        409,
        "VERSION_NOT_AVAILABLE",
        "No built version to list",
      ),
    });
    renderApp("/developer");
    fireEvent.click(await screen.findByRole("switch"));
    expect((await screen.findByRole("alert")).textContent).toContain("No built version to list");
  });

  test("agent page shows the versions table", async () => {
    mockApi({
      "GET /api/v1/auth/me": me,
      "GET /api/v1/developer/agents/support-triage": devAgent({
        versions: devAgent().versions.map((v) => ({ ...v, build_state: "built" })),
      }),
    });
    renderApp("/developer/agents/support-triage");
    const table = await screen.findByRole("table", { name: "Versions of Support Triage" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(rows[2]!.textContent).toContain("Latest");
    expect(within(rows[1]!).getByRole("link", { name: "v0.2.0" }).getAttribute("href")).toBe(
      "/developer/versions/v2",
    );
  });
});

describe("version page", () => {
  test("polls every 3 s while building and streams the build log", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let state: "building" | "built" = "building";
    let log = "step 1/3: install\n";
    const mock = mockApi({
      "GET /api/v1/auth/me": me,
      [`GET /api/v1/developer/versions/${VERSION_ID}`]: () =>
        makeVersion({
          build_state: state,
          published_at: state === "built" ? "2026-12-01T10:00:00Z" : null,
        }),
      [`GET /api/v1/developer/versions/${VERSION_ID}/build-log`]: () => log,
    });
    renderApp(`/developer/versions/${VERSION_ID}`);
    expect(await screen.findByText("Building")).toBeTruthy();
    const pre = await screen.findByTestId("build-log");
    await waitFor(() => expect(pre.textContent).toBe("step 1/3: install\n"));
    expect(pre.className).toContain("font-mono");
    expect(screen.getByText("tool:helpdesk.list_tickets")).toBeTruthy();

    log += "step 2/3: build\n";
    await act(async () => {
      await vi.advanceTimersByTimeAsync(DEV_POLL_MS);
    });
    await waitFor(() => expect(pre.textContent).toContain("step 2/3: build"));

    state = "built";
    log += "step 3/3: push\n";
    await act(async () => {
      await vi.advanceTimersByTimeAsync(DEV_POLL_MS);
    });
    expect(await screen.findByText("Built")).toBeTruthy();
    await waitFor(() => expect(pre.textContent).toContain("step 3/3: push"));

    // Polling stops once the build is finished.
    const versionCalls = mock.find("GET", `/api/v1/developer/versions/${VERSION_ID}`).length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(DEV_POLL_MS * 3);
    });
    expect(mock.find("GET", `/api/v1/developer/versions/${VERSION_ID}`).length).toBe(versionCalls);
  });

  test("shows the build error of a failed build", async () => {
    mockApi({
      "GET /api/v1/auth/me": me,
      [`GET /api/v1/developer/versions/${VERSION_ID}`]: makeVersion({
        build_state: "failed",
        build_error: "pip install failed",
      }),
      [`GET /api/v1/developer/versions/${VERSION_ID}/build-log`]: "ERROR: no matching distribution",
    });
    renderApp(`/developer/versions/${VERSION_ID}`);
    expect((await screen.findByRole("alert")).textContent).toContain("pip install failed");
    await waitFor(() =>
      expect(screen.getByTestId("build-log").textContent).toBe("ERROR: no matching distribution"),
    );
  });
});

describe("tokens", () => {
  test("create shows the token once with a copy button; list and revoke", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    let tokens: ApiToken[] = [
      {
        id: "t1",
        name: "laptop",
        prefix: "amp_abcd",
        created_at: "2026-12-01T10:00:00Z",
        last_used_at: null,
        revoked_at: null,
      },
    ];
    const raw = "amp_" + "x".repeat(40);
    const mock = mockApi({
      "GET /api/v1/auth/me": me,
      "GET /api/v1/auth/tokens": () => ({ items: tokens, next_cursor: null }),
      "POST /api/v1/auth/tokens": (call) => {
        const created = {
          id: "t2",
          name: (call.body as { name: string }).name,
          prefix: "amp_xxxx",
          created_at: "2026-12-02T10:00:00Z",
          last_used_at: null,
          revoked_at: null,
        };
        tokens = [created, ...tokens];
        return new Response(JSON.stringify({ ...created, token: raw }), { status: 201 });
      },
      "DELETE /api/v1/auth/tokens/t1": () => {
        tokens = tokens.map((t) =>
          t.id === "t1" ? { ...t, revoked_at: "2026-12-02T11:00:00Z" } : t,
        );
        return null;
      },
    });
    renderApp("/developer/tokens");
    expect(await screen.findByRole("cell", { name: "laptop" })).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Token name"), { target: { value: "ci" } });
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    const dialog = await screen.findByRole("dialog", { name: "Your new API token" });
    expect((within(dialog).getByLabelText("Token") as HTMLInputElement).value).toBe(raw);
    fireEvent.click(within(dialog).getByRole("button", { name: "Copy" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(raw));
    expect(await within(dialog).findByText("Copied to the clipboard.")).toBeTruthy();
    expect(mock.find("POST", "/api/v1/auth/tokens")[0]!.body).toEqual({ name: "ci" });

    fireEvent.click(within(dialog).getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    // The raw token is gone from the page; only the prefix remains in the list.
    expect(await screen.findByText("amp_xxxx…")).toBeTruthy();
    expect(document.body.textContent).not.toContain(raw);

    fireEvent.click(screen.getByRole("button", { name: "Revoke laptop" }));
    const confirm = await screen.findByRole("dialog", { name: 'Revoke "laptop"?' });
    fireEvent.click(within(confirm).getByRole("button", { name: "Revoke" }));
    await waitFor(() => expect(mock.find("DELETE", "/api/v1/auth/tokens/t1")).toHaveLength(1));
    expect(await screen.findByText("Revoked")).toBeTruthy();
  });
});
