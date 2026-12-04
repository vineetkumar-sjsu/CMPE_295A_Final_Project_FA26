import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import { INBOX_POLL_MS } from "../features/approvals/hooks";
import { REQUEST_ID, makeInputRequest } from "../test/fixtures";
import { makeUser, mockApi, renderApp } from "../test/utils";

const me = { user: makeUser(["buyer"]) };
const empty = { items: [], next_cursor: null };

describe("approvals bell", () => {
  test("the inbox badge updates within 10 s", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let open = [makeInputRequest()];
    mockApi({
      "GET /api/v1/auth/me": me,
      "GET /api/v1/input-requests": () => ({ items: open, next_cursor: null }),
      "GET /api/v1/developer/agents": empty,
      "GET /api/v1/catalog/agents": empty,
      "GET /api/v1/catalog/categories": { items: [] },
    });
    renderApp("/marketplace");
    expect(await screen.findByRole("link", { name: "Approvals, 1 open" })).toBeTruthy();
    expect(screen.getByTestId("approvals-count").textContent).toBe("1");

    open = [
      makeInputRequest(),
      makeInputRequest({ id: "second" }),
      makeInputRequest({ id: "third" }),
    ];
    expect(INBOX_POLL_MS).toBeLessThanOrEqual(10_000);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(INBOX_POLL_MS);
    });
    expect(await screen.findByRole("link", { name: "Approvals, 3 open" })).toBeTruthy();

    open = [];
    await act(async () => {
      await vi.advanceTimersByTimeAsync(INBOX_POLL_MS);
    });
    expect(await screen.findByRole("link", { name: "Approvals, 0 open" })).toBeTruthy();
    expect(screen.queryByTestId("approvals-count")).toBeNull();
  });
});

describe("approvals pages", () => {
  test("inbox shows open requests newest first; History shows answered and expired", async () => {
    const mock = mockApi({
      "GET /api/v1/auth/me": me,
      "GET /api/v1/input-requests": (call) => {
        const state = call.url.searchParams.get("state");
        if (state === "open")
          return {
            items: [
              makeInputRequest({ id: "a", title: "Older", created_at: "2026-12-02T09:00:00Z" }),
              makeInputRequest({ id: "b", title: "Newer", created_at: "2026-12-02T11:00:00Z" }),
            ],
            next_cursor: null,
          };
        if (state === "answered")
          return {
            items: [
              makeInputRequest({
                id: "c",
                title: "Answered one",
                state: "answered",
                answer: { choice: "approve" },
              }),
            ],
            next_cursor: null,
          };
        if (state === "expired")
          return {
            items: [makeInputRequest({ id: "d", title: "Expired one", state: "expired" })],
            next_cursor: null,
          };
        return empty;
      },
    });
    renderApp("/approvals");
    const main = await screen.findByRole("main");
    await within(main).findByRole("article", { name: "Newer" });
    const titles = within(main)
      .getAllByRole("article")
      .map((a) => a.querySelector("h2")!.textContent);
    expect(titles).toEqual(["Newer", "Older"]);
    expect(within(main).getAllByRole("link", { name: "View the run" })).toHaveLength(2);

    fireEvent.click(screen.getByRole("tab", { name: "History" }));
    expect(await within(main).findByRole("article", { name: "Answered one" })).toBeTruthy();
    expect(within(main).getByRole("article", { name: "Expired one" })).toBeTruthy();
    expect(
      mock.find("GET", "/api/v1/input-requests").map((c) => c.url.searchParams.get("state")),
    ).toEqual(expect.arrayContaining(["open", "answered", "expired", "cancelled"]));
  });

  test("/approvals/:id shows one card with a link to the run", async () => {
    mockApi({
      "GET /api/v1/auth/me": me,
      "GET /api/v1/input-requests": empty,
      [`GET /api/v1/input-requests/${REQUEST_ID}`]: makeInputRequest(),
    });
    renderApp(`/approvals/${REQUEST_ID}`);
    const card = await screen.findByRole("article", { name: "Approve 3 drafted replies" });
    await waitFor(() =>
      expect(within(card).getByRole("link", { name: "View the run" }).getAttribute("href")).toMatch(
        /^\/runs\//,
      ),
    );
  });
});
