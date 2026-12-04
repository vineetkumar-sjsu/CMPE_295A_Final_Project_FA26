import { expect, test, type Page } from "@playwright/test";

import { BASE_URL, expectAxeClean } from "./helpers";

/**
 * P2-SP-05 web security baseline.
 *
 * 1. An XSS payload in an agent description is not executed. The catalog responses are served
 *    from the browser (`page.route`), so this runs against any build of the SPA without
 *    publishing a malicious agent; the rendering under test is the real one.
 * 2. With `AM_WEB_STATIC_URL` pointing at the nginx image (`docker build apps/web` and run it),
 *    the built SPA is served with the CSP, nosniff and Referrer-Policy headers and loads without
 *    CSP violations.
 */

const XSS_DESCRIPTION = [
  "# Totally normal agent",
  "",
  '<img src="x" onerror="window.__xss = (window.__xss || 0) + 1">',
  "",
  "<script>window.__xss = (window.__xss || 0) + 1</script>",
  "",
  '<a href="javascript:window.__xss=1" id="js-link">click me</a>',
  "",
  "[markdown link](javascript:window.__xss=1)",
  "",
  '<iframe src="javascript:parent.__xss=1"></iframe>',
  "",
  '<svg onload="window.__xss=1"><circle r="5"/></svg>',
  "",
  '<div onmouseover="window.__xss=1" style="position:fixed;inset:0">hover</div>',
].join("\n");

async function appReachable(): Promise<boolean> {
  try {
    const response = await fetch(BASE_URL, { signal: AbortSignal.timeout(3000) });
    return response.ok;
  } catch {
    return false;
  }
}

async function serveXssAgent(page: Page) {
  const user = {
    id: "00000000-0000-4000-8000-000000000001",
    email: "xss@e2e.demo.local",
    display_name: "XSS Tester",
    roles: ["buyer"],
    tenant_id: "00000000-0000-4000-8000-0000000000aa",
    created_at: "2026-12-01T10:00:00Z",
  };
  const agent = {
    id: "00000000-0000-4000-8000-0000000000a1",
    slug: "xss-agent",
    name: "XSS Agent",
    summary: '<img src=x onerror="window.__xss=1"> summary',
    category: "support",
    publisher_name: '<b onmouseover="window.__xss=1">Evil</b>',
    latest_version: {
      id: "00000000-0000-4000-8000-0000000000b1",
      version: "1.0.0",
      modes: ["ready_to_use"],
      pricing: { model: "free", price_cents: 0 },
      published_at: "2026-12-01T10:00:00Z",
    },
    trust: null,
    rating_avg: null,
    rating_count: 0,
    installed: false,
  };
  const detail = {
    ...agent,
    description: XSS_DESCRIPTION,
    versions: [
      {
        id: agent.latest_version.id,
        version: "1.0.0",
        published_at: "2026-12-01T10:00:00Z",
        build_state: "built",
        cert_state: "not_required",
      },
    ],
    manifest: {
      modes: ["ready_to_use"],
      triggers: ["manual"],
      permissions: [],
      configuration_schema: { type: "object" },
      ready_to_use_defaults: {},
      required_connections: [],
      resources: { cpu: 0.5, memory_mb: 256, active_timeout_s: 60, max_input_wait_s: 60 },
      pricing: { model: "free", price_cents: 0 },
      default_policy: null,
      input_schema: null,
      result_schema: null,
    },
  };
  const empty = { items: [], next_cursor: null };
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/v1/auth/me") return route.fulfill({ json: { user } });
    if (path === "/api/v1/catalog/agents/xss-agent") return route.fulfill({ json: detail });
    if (path === "/api/v1/catalog/agents")
      return route.fulfill({ json: { items: [agent], next_cursor: null } });
    if (path === "/api/v1/catalog/categories") return route.fulfill({ json: { items: [] } });
    if (path === "/api/v1/tools") return route.fulfill({ json: { items: [] } });
    return route.fulfill({ json: empty });
  });
}

test("P2-SP-05: an XSS payload in an agent description is not executed", async ({ page }) => {
  test.skip(!(await appReachable()), `web app not reachable at ${BASE_URL}`);
  const dialogs: string[] = [];
  page.on("dialog", (d) => {
    dialogs.push(d.message());
    void d.dismiss();
  });
  await serveXssAgent(page);

  await page.goto("/marketplace");
  await expect(page.getByRole("link", { name: /XSS Agent/ })).toBeVisible();
  await page.getByRole("link", { name: /XSS Agent/ }).click();
  await expect(page.getByRole("heading", { name: "Totally normal agent" })).toBeVisible();

  const about = page.getByRole("region", { name: "About" });
  await about.hover();
  const link = about.getByRole("link", { name: "markdown link" });
  if (await link.count()) await link.click({ trial: true });
  await page.waitForTimeout(500);

  // (String expressions: the e2e tsconfig has no DOM types.)
  expect(await page.evaluate("typeof window.__xss")).toBe("undefined");
  expect(dialogs).toEqual([]);
  // Nothing active survived sanitising.
  expect(
    await about.locator("script, iframe, svg, [onerror], [onload], [onmouseover]").count(),
  ).toBe(0);
  for (const href of await about
    .locator("a")
    .evaluateAll((as) => as.map((a) => a.getAttribute("href") ?? ""))) {
    expect(href.toLowerCase()).not.toContain("javascript:");
  }
  // Summary and publisher are plain text, not HTML.
  await expect(page.getByText('<img src=x onerror="window.__xss=1"> summary')).toBeVisible();
  await expectAxeClean(page, "agent detail with an XSS description");
});

const STATIC_URL = process.env.AM_WEB_STATIC_URL ?? "";

test("P2-SP-05: the built SPA is served with the security headers and no CSP violations", async ({
  page,
}) => {
  test.skip(!STATIC_URL, "set AM_WEB_STATIC_URL to the nginx image (e.g. http://127.0.0.1:8099)");
  for (const path of ["/", "/login", "/marketplace/some-agent"]) {
    const response = await page.request.get(`${STATIC_URL}${path}`);
    expect(response.status()).toBe(200);
    const h = response.headers();
    expect(h["content-security-policy"]).toBe(
      "default-src 'self'; script-src 'self' 'unsafe-eval'; img-src 'self' data:; " +
        "style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
    );
    expect(h["x-content-type-options"]).toBe("nosniff");
    expect(h["referrer-policy"]).toBe("same-origin");
  }
  const violations: string[] = [];
  page.on("console", (m) => {
    if (/Content Security Policy/i.test(m.text())) violations.push(m.text());
  });
  await page.addInitScript({
    content:
      'document.addEventListener("securitypolicyviolation", (e) => console.error(' +
      '"Content Security Policy violation: " + e.violatedDirective + " " + e.blockedURI));',
  });
  await page.goto(`${STATIC_URL}/login`);
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  expect(violations).toEqual([]);
});
