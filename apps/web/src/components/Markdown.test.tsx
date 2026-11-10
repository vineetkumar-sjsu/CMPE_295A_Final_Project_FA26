import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { Markdown } from "./Markdown";

test("renders GFM tables (agent result summaries)", () => {
  render(<Markdown>{"| Ticket | Action |\n|---|---|\n| t-1001 | replied |"}</Markdown>);
  expect(screen.getByRole("columnheader", { name: "Ticket" })).toBeTruthy();
  expect(screen.getByRole("cell", { name: "replied" })).toBeTruthy();
});

test("sanitizes untrusted markdown", () => {
  const { container } = render(
    <Markdown>{"<script>alert(1)</script>\n\n[x](javascript:alert(1))"}</Markdown>,
  );
  expect(container.querySelector("script")).toBeNull();
  expect(container.querySelector("a")?.getAttribute("href") ?? "").not.toContain("javascript");
});
