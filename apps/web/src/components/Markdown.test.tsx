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

const ACTIVE = [
  "<script",
  "<iframe",
  "<form",
  "<svg",
  "onerror",
  "onclick",
  "onmouseover",
  "javascript:",
  "vbscript:",
  "data:text/html",
  "style=",
];

test.each([
  ['<img src="x" onerror="window.__xss=1">'],
  ['<iframe src="https://evil.example"></iframe>'],
  ['<a href="javascript:alert(1)" onclick="alert(1)">click</a>'],
  ["<svg><script>alert(1)</script></svg>"],
  ['<div style="background:url(javascript:alert(1))" onmouseover="alert(1)">hover</div>'],
  ['<form action="https://evil.example"><input name="password"></form>'],
  ["[x](vbscript:msgbox(1)) ![y](data:text/html;base64,PHNjcmlwdD4=)"],
])("strips active content: %s", (payload) => {
  const { container } = render(<Markdown>{payload}</Markdown>);
  const html = container.innerHTML.toLowerCase();
  for (const bad of ACTIVE) expect(html).not.toContain(bad);
});
