import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { App } from "./App";

afterEach(() => vi.restoreAllMocks());

test("shows control-api health", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({ status: "ok" }));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App />
    </QueryClientProvider>,
  );
  expect(await screen.findByText(/Control API: ok/)).toBeTruthy();
});
