import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

export const BASE_URL = process.env.AM_BASE_URL ?? "http://localhost:8080";

/** True when the control API answers through the base URL (the stack from `make up`). */
export async function stackReachable(): Promise<boolean> {
  try {
    const response = await fetch(`${BASE_URL}/api/v1/healthz`, {
      signal: AbortSignal.timeout(3000),
    });
    return response.ok;
  } catch {
    return false;
  }
}

/** Every page must have no `serious` or `critical` axe violations (08 §1). */
export async function expectAxeClean(page: Page, label: string): Promise<void> {
  const results = await new AxeBuilder({ page }).analyze();
  const serious = results.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => ({ page: label, id: v.id, impact: v.impact, nodes: v.nodes.map((n) => n.target) }));
  expect(serious, `axe violations on ${label}`).toEqual([]);
}

export function uniqueEmail(prefix: string): string {
  return `${prefix}-${Date.now()}-${Math.floor(Math.random() * 1e6)}@e2e.demo.local`;
}

/** Signs up through the UI and waits for the role's home page. */
export async function signUp(
  page: Page,
  roles: ("buyer" | "developer")[],
  email = uniqueEmail(roles.join("-")),
): Promise<string> {
  await page.goto("/signup");
  await expect(page.getByRole("heading", { name: "Create your account" })).toBeVisible();
  await expectAxeClean(page, "/signup");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Display name").fill("E2E User");
  await page.getByLabel("Password").fill("e2e-password-123");
  const buyer = page.getByRole("checkbox", { name: /Buyer/ });
  const developer = page.getByRole("checkbox", { name: /Developer/ });
  await buyer.setChecked(roles.includes("buyer"));
  await developer.setChecked(roles.includes("developer"));
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(roles.includes("buyer") ? /\/marketplace$/ : /\/developer$/);
  return email;
}

/** Opens Support Triage from the marketplace search; returns false when it is not published. */
export async function openSupportTriage(page: Page): Promise<boolean> {
  await page.goto("/marketplace");
  await page.getByLabel("Search agents").fill("support");
  const card = page.getByRole("link", { name: /Support Triage/ });
  try {
    await card.first().waitFor({ timeout: 5000 });
  } catch {
    return false;
  }
  await expectAxeClean(page, "/marketplace");
  await card.first().click();
  await expect(page.getByRole("heading", { name: "Support Triage" })).toBeVisible();
  await expectAxeClean(page, "/marketplace/support-triage");
  return true;
}
