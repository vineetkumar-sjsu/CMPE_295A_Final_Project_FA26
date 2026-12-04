import { expect, test, type Page } from "@playwright/test";

import { expectAxeClean, signUp, stackReachable } from "./helpers";

/**
 * Phase 2 browser flow (docs/plan/08 §4, 11 §P2-SP-04) against `make up` with
 * `AM_PLATFORM_PHASE=2` and the mock LLM: add a connection → configurable install with a policy →
 * refund approval → pause. Every page visited gets an axe scan, at desktop width and at 375 px.
 *
 * Stripe: adding a connection makes the broker verify the key with api.stripe.com. Without
 * `AM_STRIPE_TEST_KEY` the spec intercepts that one `POST /api/v1/connections` (and serves the
 * resulting connection from `GET /api/v1/connections`) in the browser. A live key is always sent
 * to the real API, which must reject it.
 *
 * Refund approval: the configurable install talks to the buyer's own Stripe account, whose
 * customers are not the sandbox helpdesk's, so the refund itself runs on a ready-to-use install
 * (sandbox Stripe). The mock LLM refunds $29, so the policy is edited to ask above $20.
 *
 * Skipped when the stack is down or support-refund is not published (it is published by the P2
 * demo: `make demo-p2-check`, or `agentmkt publish agents/support_refund`).
 */

const RUN_TIMEOUT = Number(process.env.AM_E2E_RUN_TIMEOUT_MS ?? 180_000);
const STRIPE_KEY = process.env.AM_STRIPE_TEST_KEY ?? "";
// Built at runtime so secret scanners do not mistake the placeholder for a real key.
const FAKE_KEY = ["rk", "test", "e2eFakeKey0000000000abcd"].join("_");

test.beforeAll(async () => {
  test.skip(!(await stackReachable()), "stack not reachable (run `make up`)");
});

/** Serves a fake verified Stripe connection when no real test key is configured. */
async function fakeStripeConnection(page: Page): Promise<void> {
  let created: Record<string, unknown> | null = null;
  await page.route("**/api/v1/connections", async (route) => {
    const request = route.request();
    if (request.method() === "POST") {
      const body = request.postDataJSON() as { label: string; api_key: string };
      if (body.api_key !== FAKE_KEY) return route.continue();
      const now = new Date().toISOString();
      created = {
        id: "00000000-0000-4000-8000-00000000e2e0",
        connector: "stripe",
        label: body.label,
        auth_kind: "api_key",
        key_hint: `${FAKE_KEY.slice(0, 8)}…${FAKE_KEY.slice(-4)}`,
        status: "active",
        last_verified_at: now,
        created_at: now,
      };
      return route.fulfill({ status: 201, json: created });
    }
    if (request.method() === "GET" && created) {
      const response = await route.fetch();
      const real = (await response.json()) as { items: unknown[] };
      return route.fulfill({ response, json: { items: [created, ...real.items] } });
    }
    return route.continue();
  });
}

async function openSupportRefund(page: Page): Promise<boolean> {
  await page.goto("/marketplace");
  await page.getByLabel("Search agents").fill("refund customers");
  const card = page.getByRole("link", { name: /Support Refund/ });
  try {
    await card.first().waitFor({ timeout: 8000 });
  } catch {
    return false;
  }
  await page.getByLabel("Sort by").selectOption("reliability");
  await expect(card.first()).toBeVisible();
  await expectAxeClean(page, "/marketplace (reliability sort)");
  await card.first().click();
  await expect(page.getByRole("heading", { name: "Support Refund", level: 1 })).toBeVisible();
  return true;
}

test("P2: add connection → configurable install with policy → refund approval → pause", async ({
  page,
}) => {
  test.setTimeout(RUN_TIMEOUT * 2 + 120_000);
  await signUp(page, ["buyer"]);

  // 1. Connections: a live key is rejected by the real API, then a test key is added.
  await page
    .getByRole("navigation", { name: "Console navigation" })
    .getByRole("link", { name: "Connections" })
    .click();
  await expect(page.getByRole("heading", { name: "Connections", level: 1 })).toBeVisible();
  await expectAxeClean(page, "/connections");
  const keyInput = page.getByLabel("Stripe test secret key");
  await keyInput.fill("sk_live_e2eNotAllowed0000000000");
  await page.getByRole("button", { name: "Add Stripe test key" }).click();
  await expect(keyInput).toHaveAttribute("aria-invalid", "true");
  if (!STRIPE_KEY) await fakeStripeConnection(page);
  await keyInput.fill(STRIPE_KEY || FAKE_KEY);
  await page.getByRole("button", { name: "Add Stripe test key" }).click();
  const row = page.getByRole("row", { name: /Stripe test account/ });
  await expect(row.getByText("Active")).toBeVisible();
  await expectAxeClean(page, "/connections with a connection");

  // 2. Discovery: trust box and default policy on the detail page.
  test.skip(!(await openSupportRefund(page)), "support-refund is not published in this stack");
  const trust = page.getByRole("region", { name: "Trust" });
  await expect(trust).toBeVisible();
  await expect(page.getByRole("region", { name: "Default policy" })).toContainText(
    "stripe.create_refund",
  );
  await expectAxeClean(page, "/marketplace/support-refund");
  const report = trust.getByRole("link", { name: "View certification report" });
  if (await report.isVisible()) {
    await report.click();
    await expect(page.getByRole("heading", { name: /Certification report/ })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Static checks" })).toBeVisible();
    await expectAxeClean(page, "certification report");
    await page.goBack();
  }

  // 3. Configurable install: Connections (already connected), Settings, Policy, Review.
  await page.getByRole("link", { name: "Install", exact: true }).click();
  await page.getByRole("radio", { name: /Configurable/ }).check();
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("checkbox", { name: /I allow Support Refund/ }).check();
  await page.getByRole("button", { name: "Next" }).click();
  const required = page.getByRole("list", { name: "Required connections" });
  await expect(required.getByText("Connected")).toBeVisible();
  await expectAxeClean(page, "install wizard: connections");
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByLabel(/Largest refund the agent may make/).fill("10000");
  await page.getByRole("button", { name: "Next" }).click();

  const cap = page.getByLabel("Daily spend cap ($)");
  await expect(cap).toHaveValue("500");
  await expect(page.getByLabel("Amount ($)")).toHaveValue("50");
  await cap.fill("200");
  await expect(page.getByTestId("policy-preview")).toContainText("Spend at most $200.00 per day");
  await expectAxeClean(page, "install wizard: policy");
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByText("Spend at most $200.00 per day")).toBeVisible();
  await expectAxeClean(page, "install wizard: review");
  await page.getByRole("button", { name: "Install" }).click();
  await expect(page).toHaveURL(/\/installations\/[0-9a-f-]{36}$/);
  await expect(page.getByRole("heading", { name: "Spend today" })).toBeVisible();
  await expectAxeClean(page, "/installations/:id (configurable)");

  await page.getByRole("tab", { name: "Policy" }).click();
  const effective = page.getByTestId("effective-rules");
  await expect(effective).toContainText("Spend at most $200.00 per day");
  await expect(effective).toContainText("when amount is greater than $50.00");
  await expectAxeClean(page, "/installations/:id policy");
  for (const tab of ["Schedules", "Webhooks", "Knowledge"]) {
    await page.getByRole("tab", { name: tab }).click();
    await expect(page.getByRole("tabpanel").getByRole("heading").first()).toBeVisible();
    await expectAxeClean(page, `/installations/:id ${tab.toLowerCase()}`);
  }

  // 4. Swap to a ready-to-use install (sandbox Stripe) for the refund.
  await page.getByRole("tab", { name: "Settings" }).click();
  await page.getByRole("button", { name: "Uninstall" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Uninstall" }).click();
  await expect(page).toHaveURL(/\/installations$/);

  await page.goto("/marketplace/support-refund/install");
  await page.getByRole("radio", { name: /Ready to use/ }).check();
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("checkbox", { name: /I allow Support Refund/ }).check();
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByLabel("Daily spend cap ($)")).toBeVisible();
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Install" }).click();
  await expect(page).toHaveURL(/\/installations\/[0-9a-f-]{36}$/);
  const installationUrl = page.url();

  // Edit the policy: ask before refunds over $20 (the mock agent refunds $29).
  await page.getByRole("tab", { name: "Policy" }).click();
  await page.getByLabel("Amount ($)").fill("20");
  await page.getByRole("button", { name: "Save policy" }).click();
  await expect(page.getByTestId("effective-rules")).toContainText(
    "when amount is greater than $20.00",
  );

  // 5. Run → policy approval for the refund → approve → succeeded.
  await page.getByRole("tab", { name: "Overview" }).click();
  await page.getByRole("button", { name: "Run Support Refund now" }).click();
  // support-refund has an input_schema (webhook event), so Run now asks for input first.
  const runDialog = page.getByRole("dialog", { name: "Run Support Refund" });
  await expect(runDialog).toBeVisible();
  await expectAxeClean(page, "run input dialog");
  await runDialog.getByRole("button", { name: "Start run" }).click();
  await expect(page).toHaveURL(/\/runs\/[0-9a-f-]{36}$/);
  const waiting = page.getByRole("region", { name: "Waiting for you" });
  const card = waiting.getByRole("article").first();
  await expect(card).toBeVisible({ timeout: RUN_TIMEOUT });
  await expect(card.getByText("Policy approval")).toBeVisible();
  await expect(card).toContainText(/Refund \$29\.00 on charge/);
  await expectAxeClean(page, "/runs/:id with a refund approval");
  await page.setViewportSize({ width: 375, height: 812 });
  await expectAxeClean(page, "/runs/:id refund approval at 375 px");
  await page.setViewportSize({ width: 1280, height: 800 });

  // Approve every refund the run asks about until it finishes.
  const succeeded = page.getByText("Succeeded", { exact: true }).first();
  const deadline = Date.now() + RUN_TIMEOUT;
  while (!(await succeeded.isVisible()) && Date.now() < deadline) {
    const approve = waiting.getByRole("button", { name: "Approve" }).first();
    if (await approve.isVisible()) await approve.click();
    await page.waitForTimeout(1000);
  }
  await expect(succeeded).toBeVisible();
  await expectAxeClean(page, "/runs/:id succeeded");

  // 6. Pause (confirm) → Paused; the audit log shows the refund tool call.
  await page.goto(installationUrl);
  await page.getByRole("button", { name: "Pause" }).click();
  const dialog = page.getByRole("dialog", { name: "Pause Support Refund?" });
  await expect(dialog).toContainText(
    "Pausing cancels running runs and blocks all actions within 5 seconds.",
  );
  await expectAxeClean(page, "pause dialog");
  await dialog.getByRole("button", { name: "Pause" }).click();
  await expect(page.getByRole("button", { name: "Resume" })).toBeVisible();
  await expect(page.getByText("Paused", { exact: true }).first()).toBeVisible();
  await page.setViewportSize({ width: 375, height: 812 });
  await expectAxeClean(page, "/installations/:id paused at 375 px");
  await page.setViewportSize({ width: 1280, height: 800 });

  await page.goto("/audit?action=tool.call");
  await expect(page.getByText("stripe.create_refund", { exact: true }).first()).toBeVisible();
  await expectAxeClean(page, "/audit");
});

test("P2: console pages are reachable and axe clean (desktop and 375 px)", async ({ page }) => {
  await signUp(page, ["buyer"]);
  const paths = ["/connections", "/usage", "/audit"];
  for (const path of paths) {
    await page.goto(path);
    await expect(page.getByRole("main").getByRole("heading", { level: 1 })).toBeVisible();
    await expectAxeClean(page, path);
  }
  await page.setViewportSize({ width: 375, height: 812 });
  for (const path of paths) {
    await page.goto(path);
    await expect(page.getByRole("main").getByRole("heading", { level: 1 })).toBeVisible();
    await expectAxeClean(page, `${path} at 375 px`);
  }
});
