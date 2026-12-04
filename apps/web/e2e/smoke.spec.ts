import { expect, test } from "@playwright/test";

import { expectAxeClean, stackReachable } from "./helpers";

test.beforeAll(async () => {
  test.skip(!(await stackReachable()), "stack not reachable (run `make up`)");
});

test("signed-out visitors land on the login page, which has no serious axe violations", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await expect(page.getByText("AgentMkt")).toBeVisible();
  await expectAxeClean(page, "/login");
});
