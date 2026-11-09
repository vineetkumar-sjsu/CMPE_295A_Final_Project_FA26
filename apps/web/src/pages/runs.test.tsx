import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";

import type { RunEvent } from "../api/types";
import { RunTimeline } from "../components/RunTimeline";
import { useRunEvents } from "../features/runs/useRunEvents";
import {
  INSTALLATION_ID,
  REQUEST_ID,
  RUN_ID,
  makeEvent,
  makeInputRequest,
  makeInstallation,
  makeRun,
  makeRunSummary,
} from "../test/fixtures";
import { FakeEventSource, makeUser, mockApi, renderApp, renderWithProviders } from "../test/utils";

const empty = { items: [], next_cursor: null };
const tools = {
  items: [
    {
      name: "helpdesk.reply_ticket",
      title: "Reply to a helpdesk ticket",
      description: "",
      risk: "high",
      side_effect: true,
      connector: "helpdesk",
    },
  ],
};

beforeEach(() => {
  FakeEventSource.reset();
  vi.stubGlobal("EventSource", FakeEventSource);
});

function runApi(overrides: Record<string, unknown> = {}) {
  return mockApi({
    "GET /api/v1/auth/me": { user: makeUser(["buyer"]) },
    "GET /api/v1/input-requests": empty,
    "GET /api/v1/tools": tools,
    [`GET /api/v1/runs/${RUN_ID}`]: makeRun(),
    [`GET /api/v1/runs/${RUN_ID}/events`]: empty,
    ...overrides,
  } as Parameters<typeof mockApi>[0]);
}

describe("run page: live timeline over SSE", () => {
  test("subscribes, appends deduplicated events, updates state and closes on terminal", async () => {
    let run = makeRun({ state: "running" });
    runApi({ [`GET /api/v1/runs/${RUN_ID}`]: () => run });
    renderApp(`/runs/${RUN_ID}`);
    await screen.findByRole("heading", { name: /Support Triage/ });
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
    const es = FakeEventSource.last;
    expect(es.url).toBe(`/api/v1/runs/${RUN_ID}/stream?after_seq=0`);

    act(() => {
      es.emit(
        "run_event",
        makeEvent(1, "log", { level: "info", message: "Listing tickets", fields: {} }, "agent"),
      );
      es.emit(
        "run_event",
        makeEvent(1, "log", { level: "info", message: "Listing tickets", fields: {} }, "agent"),
      );
      es.emit("run_event", makeEvent(2, "progress", { percent: 50, message: "Drafting" }, "agent"));
    });
    // TanStack Query notifies observers on the next tick.
    expect(await screen.findByText("Drafting")).toBeTruthy();
    expect(screen.getAllByText("Listing tickets")).toHaveLength(1);
    expect(screen.getByTestId("timeline-live").textContent).toBe("Progress 50%: Drafting");

    run = makeRun({ state: "waiting_input", open_input_request_ids: [] });
    act(() =>
      es.emit("run_state", {
        state: "waiting_input",
        current_attempt: 1,
        open_input_request_ids: [],
      }),
    );
    expect(await screen.findByText("Waiting input")).toBeTruthy();
    expect(es.closed).toBe(false);

    run = makeRun({
      state: "succeeded",
      finished_at: "2026-12-02T10:02:00Z",
      result: { summary_markdown: "Replied to **2** tickets.", replied: 2 },
    });
    act(() =>
      es.emit("run_state", { state: "succeeded", current_attempt: 1, open_input_request_ids: [] }),
    );
    // Closed immediately on the terminal state (no waiting for the server to end the stream).
    expect(es.closed).toBe(true);
    expect(await screen.findByText("Ended")).toBeTruthy();
    // The run is refetched: result panel with markdown and a raw JSON toggle.
    expect((await screen.findByText("2")).tagName).toBe("STRONG");
    fireEvent.click(screen.getByRole("button", { name: "Raw JSON" }));
    expect(screen.getByText(/"replied": 2/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Cancel run" })).toBeNull();
  });

  test("falls back to polling after 3 SSE failures before a terminal state", async () => {
    let polls = 0;
    const mock = runApi({
      [`GET /api/v1/runs/${RUN_ID}/events`]: (call: { url: URL }) => {
        polls += 1;
        const after = Number(call.url.searchParams.get("after_seq"));
        return after < 5
          ? {
              items: [
                makeEvent(
                  5,
                  "log",
                  { level: "warning", message: "Polled event", fields: {} },
                  "agent",
                ),
              ],
              next_cursor: null,
            }
          : empty;
      },
      [`GET /api/v1/runs/${RUN_ID}`]: () =>
        polls >= 2
          ? makeRun({
              state: "failed",
              error: { code: "AGENT_ERROR", message: "boom", retryable: false },
            })
          : makeRun(),
    });
    renderApp(`/runs/${RUN_ID}`);
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
    const es = FakeEventSource.last;
    act(() =>
      es.emit(
        "run_event",
        makeEvent(4, "log", { level: "info", message: "Via SSE", fields: {} }, "agent"),
      ),
    );
    expect(await screen.findByText("Via SSE")).toBeTruthy();
    act(() => es.fail());
    act(() => es.fail());
    expect(mock.find("GET", `/api/v1/runs/${RUN_ID}/events`)).toHaveLength(0);
    expect(screen.queryByText("Live (polling)")).toBeNull();
    act(() => es.fail());
    expect(es.closed).toBe(true);
    expect(await screen.findByText("Live (polling)")).toBeTruthy();
    expect(await screen.findByText("Polled event")).toBeTruthy();
    expect(
      mock.find("GET", `/api/v1/runs/${RUN_ID}/events`)[0]!.url.searchParams.get("after_seq"),
    ).toBe("4");

    // Polls every 2 s until the run is terminal.
    expect(await screen.findByText("Run failed", {}, { timeout: 4000 })).toBeTruthy();
    expect(screen.getByText("AGENT_ERROR")).toBeTruthy();
    expect(await screen.findByText("Ended")).toBeTruthy();
    const count = polls;
    await new Promise((r) => setTimeout(r, 2200));
    expect(polls).toBe(count);
  }, 10_000);

  test("shows open input requests as ApprovalCards and cancels", async () => {
    const mock = runApi({
      [`GET /api/v1/runs/${RUN_ID}`]: makeRun({
        state: "waiting_input",
        open_input_request_ids: [REQUEST_ID],
      }),
      [`GET /api/v1/input-requests/${REQUEST_ID}`]: makeInputRequest(),
      [`POST /api/v1/runs/${RUN_ID}/cancel`]: () =>
        new Response(JSON.stringify(makeRun({ state: "cancelling" })), { status: 202 }),
    });
    renderApp(`/runs/${RUN_ID}`);
    const section = await screen.findByRole("region", { name: "Waiting for you" });
    expect(
      await within(section).findByRole("article", { name: "Approve 3 drafted replies" }),
    ).toBeTruthy();
    expect(screen.getByText("1 / 3")).toBeTruthy();
    expect(screen.getByText("$0.0012")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel run" }));
    await waitFor(() => expect(mock.find("POST", `/api/v1/runs/${RUN_ID}/cancel`)).toHaveLength(1));
    expect(await screen.findByRole("button", { name: "Cancelling…" })).toBeTruthy();
  });
});

describe("useRunEvents reconnect", () => {
  function Harness() {
    const { events, mode } = useRunEvents(RUN_ID, { reconnectMs: 10 });
    return (
      <p>
        {mode}:{events.length}
      </p>
    );
  }

  test("re-opens the EventSource with after_seq when the browser gives up", async () => {
    runApi();
    renderWithProviders(<Harness />);
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
    act(() =>
      FakeEventSource.last.emit(
        "run_event",
        makeEvent(7, "metric", { name: "tickets", value: 3, unit: null }, "agent"),
      ),
    );
    act(() => FakeEventSource.last.fail(true));
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(2));
    expect(FakeEventSource.last.url).toBe(`/api/v1/runs/${RUN_ID}/stream?after_seq=7`);
    expect(screen.getByText("live:1")).toBeTruthy();
  });
});

describe("timeline rendering", () => {
  const events: RunEvent[] = [
    makeEvent(1, "state_changed", { from: null, to: "queued", reason: null }),
    makeEvent(2, "state_changed", { from: "queued", to: "preparing", reason: null }),
    makeEvent(3, "attempt_started", { attempt: 1 }),
    makeEvent(
      4,
      "log",
      { level: "error", message: "Something odd", fields: { ticket: "t-1" } },
      "agent",
    ),
    makeEvent(5, "progress", { percent: 10, message: "Step one" }, "agent"),
    makeEvent(6, "progress", { percent: 60, message: "Step two" }, "agent"),
    makeEvent(7, "metric", { name: "tickets_seen", value: 5, unit: "tickets" }, "agent"),
    makeEvent(
      8,
      "artifact",
      { name: "summary.md", media_type: "text/markdown", content: "# Report\n**bold**" },
      "agent",
    ),
    makeEvent(
      9,
      "artifact",
      { name: "data.json", media_type: "application/json", content: '{"a":1}' },
      "agent",
    ),
    makeEvent(
      10,
      "artifact",
      { name: "rows.csv", media_type: "text/csv", content: "id,name\n1,Ann\n" },
      "agent",
    ),
    makeEvent(
      11,
      "artifact",
      { name: "notes.txt", media_type: "text/plain", content: "plain text" },
      "agent",
    ),
    makeEvent(12, "llm_call", {
      profile: "fast",
      provider: "mock",
      model: "m",
      input_tokens: 1000,
      output_tokens: 234,
      cost_micros: 1200,
      latency_ms: 5,
    }),
    makeEvent(13, "tool_call", {
      tool: "helpdesk.reply_ticket",
      decision: "allow",
      status: "ok",
      error_code: null,
      args_redacted: { ticket_id: "t-1", body: "***" },
      backend: "sandbox",
    }),
    makeEvent(14, "input_requested", {
      input_request_id: REQUEST_ID,
      key: "replies:x",
      kind: "agent",
      title: "Approve replies",
    }),
    makeEvent(15, "input_answered", {
      input_request_id: REQUEST_ID,
      key: "replies:x",
      summary: "approve",
    }),
    makeEvent(16, "input_expired", { input_request_id: "e1", key: "k" }),
    makeEvent(17, "input_cancelled", { input_request_id: "c1", key: "k" }),
    makeEvent(18, "attempt_finished", {
      attempt: 1,
      outcome: "crashed",
      error_code: "AGENT_EXITED",
    }),
    makeEvent(19, "something_new", { x: 1 }),
  ];

  test("every P1 event type renders", async () => {
    mockApi({ "GET /api/v1/tools": tools });
    renderWithProviders(<RunTimeline events={events} />);
    const list = await screen.findByRole("list", { name: "Run events" });
    const item = (type: string) =>
      [...list.querySelectorAll(`li[data-type="${type}"]`)] as HTMLElement[];

    expect(item("state_changed")[0]!.textContent).toContain("Queued");
    expect(item("state_changed")[1]!.textContent).toContain("Queued → Preparing");
    expect(item("attempt_started")[0]!.textContent).toContain("Attempt 1 started");

    const log = item("log")[0]!;
    expect(log.textContent).toContain("Error: ");
    expect(log.textContent).toContain("Something odd");
    expect(within(log).getByText("Fields").tagName).toBe("SUMMARY");

    // Consecutive progress events collapse into the latest.
    expect(item("progress")).toHaveLength(1);
    expect(item("progress")[0]!.textContent).toContain("Step two");
    expect(
      within(item("progress")[0]!).getByRole("progressbar").getAttribute("aria-valuenow"),
    ).toBe("60");

    expect(item("metric")[0]!.textContent).toContain("tickets_seen: 5 tickets");

    const [md, js, csv, txt] = item("artifact");
    expect(within(md!).getByRole("heading", { name: "Report" })).toBeTruthy();
    expect(within(md!).getByText("bold").tagName).toBe("STRONG");
    expect(js!.querySelector("pre")!.textContent).toBe('{\n  "a": 1\n}');
    expect(
      within(csv!)
        .getAllByRole("columnheader")
        .map((c) => c.textContent),
    ).toEqual(["id", "name"]);
    expect(within(csv!).getByRole("cell", { name: "Ann" })).toBeTruthy();
    expect(txt!.querySelector("pre")!.textContent).toBe("plain text");

    expect(item("llm_call")[0]!.textContent).toContain("AI call · fast · 1,234 tokens · $0.0012");

    const tool = item("tool_call")[0]!;
    expect(await within(tool).findByText("Reply to a helpdesk ticket")).toBeTruthy();
    expect(within(tool).getByText("allow · ok")).toBeTruthy();
    expect(within(tool).getByText("Arguments (redacted)").tagName).toBe("SUMMARY");
    expect(tool.textContent).toContain('"body": "***"');

    for (const type of ["input_requested", "input_answered"]) {
      expect(
        within(item(type)[0]!).getByRole("link", { name: "Open the request" }).getAttribute("href"),
      ).toBe(`/approvals/${REQUEST_ID}`);
    }
    expect(item("input_requested")[0]!.textContent).toContain("Asked: Approve replies.");
    expect(item("input_answered")[0]!.textContent).toContain("Answered: approve.");
    expect(item("input_expired")[0]!.textContent).toContain("expired");
    expect(item("input_cancelled")[0]!.textContent).toContain("cancelled");
    expect(item("attempt_finished")[0]!.textContent).toContain(
      "Attempt 1 finished: Crashed (AGENT_EXITED)",
    );
    expect(item("something_new")[0]!.textContent).toContain("Something new");

    // The live region announces the newest event.
    expect(screen.getByTestId("timeline-live").getAttribute("aria-live")).toBe("polite");
  });
});

describe("runs list", () => {
  test("filters by installation, state and trigger and shows cost", async () => {
    const mock = mockApi({
      "GET /api/v1/auth/me": { user: makeUser(["buyer"]) },
      "GET /api/v1/input-requests": empty,
      "GET /api/v1/installations": { items: [makeInstallation()], next_cursor: null },
      "GET /api/v1/runs": { items: [makeRunSummary({ cost_micros: 25_000 })], next_cursor: null },
    });
    const { router } = renderApp("/runs");
    expect(await screen.findByText("$0.0250")).toBeTruthy();
    await screen.findByRole("option", { name: "Support Triage" });
    fireEvent.change(screen.getByLabelText("Installation"), { target: { value: INSTALLATION_ID } });
    fireEvent.change(screen.getByLabelText("State"), { target: { value: "failed" } });
    fireEvent.change(screen.getByLabelText("Trigger"), { target: { value: "manual" } });
    await waitFor(() => {
      const last = mock.find("GET", "/api/v1/runs").at(-1)!.url.searchParams;
      expect(last.get("installation_id")).toBe(INSTALLATION_ID);
      expect(last.get("state")).toBe("failed");
      expect(last.get("trigger")).toBe("manual");
    });
    expect(router.state.location.search).toContain("state=failed");
  });
});
