import { expect, test } from "@playwright/test";

import { expectAxeClean, openSupportTriage, signUp, stackReachable } from "./helpers";

/**
 * Phase 1 browser flows (docs/plan/08 §4) against `make up` (mock LLM, seeded). Every page visited
 * gets an axe scan. Skipped when the stack is not reachable; the Support Triage flows are skipped
 * when the agent has not been published yet (the P1 demo publishes it with the CLI).
 */

const RUN_TIMEOUT = Number(process.env.AM_E2E_RUN_TIMEOUT_MS ?? 180_000);

test.beforeAll(async () => {
  test.skip(!(await stackReachable()), "stack not reachable (run `make up`)");
});

test("P1: sign up → install support-triage (ready-to-use) → run → approve → succeeded", async ({
  page,
}) => {
  test.setTimeout(RUN_TIMEOUT * 2 + 60_000);
  await signUp(page, ["buyer"]);
  test.skip(!(await openSupportTriage(page)), "support-triage is not published in this stack");

  await page.getByRole("link", { name: "Install", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Install Support Triage" })).toBeVisible();
  await page.getByRole("radio", { name: /Ready to use/ }).check();
  await expectAxeClean(page, "install wizard: mode");
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("checkbox", { name: /I allow Support Triage/ }).check();
  await expectAxeClean(page, "install wizard: permissions");
  await page.getByRole("button", { name: "Next" }).click();
  // Policy step (P2; the agent can reply to tickets): keep the defaults.
  await expect(page.getByRole("heading", { name: "Policy" })).toBeVisible();
  await page.getByRole("button", { name: "Next" }).click();
  await expectAxeClean(page, "install wizard: review");
  await page.getByRole("button", { name: "Install" }).click();

  await expect(page).toHaveURL(/\/installations\/[0-9a-f-]{36}$/);
  await expect(page.getByRole("link", { name: /Open sandbox/ })).toBeVisible();
  await expectAxeClean(page, "/installations/:id");

  await page.getByRole("button", { name: "Run Support Triage now" }).click();
  await expect(page).toHaveURL(/\/runs\/[0-9a-f-]{36}$/);
  await expect(page.getByRole("heading", { name: "Timeline" })).toBeVisible();
  await expectAxeClean(page, "/runs/:id");

  // The agent drafts replies and asks for approval.
  const waiting = page.getByRole("region", { name: "Waiting for you" });
  const card = waiting.getByRole("article").first();
  await expect(card).toBeVisible({ timeout: RUN_TIMEOUT });
  await expect(card.getByRole("table")).toBeVisible();
  await expectAxeClean(page, "/runs/:id with approval");

  // The approval screen must work at 375 px.
  await page.setViewportSize({ width: 375, height: 812 });
  const approve = card.getByRole("button", { name: "Approve" });
  const reject = card.getByRole("button", { name: "Reject" });
  const [a, r] = [await approve.boundingBox(), await reject.boundingBox()];
  expect(a && r && r.y > a.y, "buttons are stacked at 375 px").toBeTruthy();
  await expectAxeClean(page, "/runs/:id at 375 px");
  await approve.click();

  await expect(page.getByText("Succeeded", { exact: true }).first()).toBeVisible({
    timeout: RUN_TIMEOUT,
  });
  await expect(page.getByRole("heading", { name: "Result" })).toBeVisible();
  await expectAxeClean(page, "/runs/:id succeeded");
});

test("P1: configurable install with settings", async ({ page }) => {
  await signUp(page, ["buyer"]);
  test.skip(!(await openSupportTriage(page)), "support-triage is not published in this stack");

  await page.getByRole("link", { name: "Install", exact: true }).click();
  await page.getByRole("radio", { name: /Configurable/ }).check();
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("checkbox", { name: /I allow Support Triage/ }).check();
  await page.getByRole("button", { name: "Next" }).click();

  const tickets = page.getByLabel(/Tickets per run/);
  await expect(tickets).toHaveValue("10");
  await expectAxeClean(page, "install wizard: settings");
  await tickets.fill("3");
  await page.getByLabel(/Tone of the replies/).selectOption({ label: "formal" });
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByRole("heading", { name: "Policy" })).toBeVisible();
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Install" }).click();

  await expect(page).toHaveURL(/\/installations\/[0-9a-f-]{36}$/);
  await page.getByRole("tab", { name: "Settings" }).click();
  await expect(page.getByLabel(/Tickets per run/)).toHaveValue("3");
  await expectAxeClean(page, "/installations/:id settings");
});

test("P1: console pages are reachable and axe clean (desktop and 375 px)", async ({ page }) => {
  await signUp(page, ["buyer"]);
  await expectAxeClean(page, "/marketplace");
  for (const path of ["/installations", "/runs", "/approvals", "/approvals?tab=history"]) {
    await page.goto(path);
    await expect(page.getByRole("main").getByRole("heading", { level: 1 })).toBeVisible();
    await expectAxeClean(page, path);
  }
  await page.setViewportSize({ width: 375, height: 812 });
  for (const path of ["/approvals", "/marketplace"]) {
    await page.goto(path);
    await expect(page.getByRole("main").getByRole("heading", { level: 1 })).toBeVisible();
    await expectAxeClean(page, `${path} at 375 px`);
  }
});

test("P1: developer tokens page (create shown once, list, revoke)", async ({ page }) => {
  await signUp(page, ["developer"]);
  await expect(page.getByRole("heading", { name: "My agents" })).toBeVisible();
  await expectAxeClean(page, "/developer");

  await page
    .getByRole("navigation", { name: "Developer navigation" })
    .getByRole("link", { name: "API tokens" })
    .click();
  await expect(page.getByRole("heading", { name: "API tokens", level: 1 })).toBeVisible();
  await expectAxeClean(page, "/developer/tokens");

  await page.getByLabel("Token name").fill("e2e-ci");
  await page.getByRole("button", { name: "Create token" }).click();
  const dialog = page.getByRole("dialog", { name: "Your new API token" });
  await expect(dialog).toBeVisible();
  const raw = await dialog.getByLabel("Token").inputValue();
  expect(raw).toMatch(/^amp_[0-9A-Za-z]{40}$/);
  await expectAxeClean(page, "/developer/tokens (token modal)");
  await dialog.getByRole("button", { name: "Done" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText(raw)).toHaveCount(0);

  const row = page.getByRole("row", { name: /e2e-ci/ });
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "Revoke e2e-ci" }).click();
  await page
    .getByRole("dialog", { name: 'Revoke "e2e-ci"?' })
    .getByRole("button", { name: "Revoke" })
    .click();
  await expect(row.getByText("Revoked")).toBeVisible();
});

test("P1: login with next and sign out", async ({ page }) => {
  const email = await signUp(page, ["buyer"]);
  await page.getByRole("button", { name: /E2E User/ }).click();
  await page.getByRole("menuitem", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login$/);

  await page.goto("/runs");
  await expect(page).toHaveURL(/\/login\?next=%2Fruns$/);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("e2e-password-123");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/runs$/);
});
