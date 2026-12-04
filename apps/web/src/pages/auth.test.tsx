import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";

import { apiError, makeUser, mockApi, renderApp } from "../test/utils";

function fill(label: RegExp | string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

describe("login", () => {
  test("signs in and follows ?next", async () => {
    let signedIn = false;
    const mock = mockApi({
      "GET /api/v1/auth/me": () =>
        signedIn ? { user: makeUser(["buyer"]) } : apiError(401, "UNAUTHENTICATED"),
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return { user: makeUser(["buyer"]) };
      },
      "GET /api/v1/input-requests": { items: [], next_cursor: null },
      "GET /api/v1/runs": { items: [], next_cursor: null },
    });
    const { router } = renderApp("/login?next=%2Fruns");
    await screen.findByRole("heading", { name: "Sign in" });
    fill("Email", "buyer@demo.local");
    fill("Password", "demo-password-1");
    fireEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/runs"));
    expect(mock.find("POST", "/api/v1/auth/login")[0]!.body).toEqual({
      email: "buyer@demo.local",
      password: "demo-password-1",
    });
  });

  test("shows the error with its request id for bad credentials", async () => {
    mockApi({
      "GET /api/v1/auth/me": apiError(401, "UNAUTHENTICATED"),
      "POST /api/v1/auth/login": apiError(
        401,
        "INVALID_CREDENTIALS",
        "Email or password is incorrect",
      ),
    });
    const { router } = renderApp("/login");
    await screen.findByRole("heading", { name: "Sign in" });
    fill("Email", "x@demo.local");
    fill("Password", "wrong-password");
    fireEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Email or password is incorrect");
    expect(alert.textContent).toContain("req-123");
    expect(router.state.location.pathname).toBe("/login");
  });

  test("ignores an off-site next", async () => {
    mockApi({
      "GET /api/v1/auth/me": { user: makeUser(["developer"]) },
      "GET /api/v1/developer/agents": { items: [], next_cursor: null },
    });
    const { router } = renderApp("/login?next=%2F%2Fevil.example");
    await waitFor(() => expect(router.state.location.pathname).toBe("/developer"));
  });
});

describe("401 redirect", () => {
  test("a protected page redirects to /login with next", async () => {
    mockApi({ "GET /api/v1/auth/me": apiError(401, "UNAUTHENTICATED") });
    const { router } = renderApp("/installations?x=1");
    await screen.findByRole("heading", { name: "Sign in" });
    expect(router.state.location.pathname).toBe("/login");
    expect(router.state.location.search).toBe(`?next=${encodeURIComponent("/installations?x=1")}`);
  });

  test("a 401 from any API call while signed in redirects with next", async () => {
    mockApi({
      "GET /api/v1/auth/me": { user: makeUser(["buyer"]) },
      // e.g. the session expired: the approvals bell's poll gets a 401.
      "GET /api/v1/input-requests": apiError(401, "UNAUTHENTICATED"),
      "GET /api/v1/runs": { items: [], next_cursor: null },
      "GET /api/v1/installations": { items: [], next_cursor: null },
    });
    const { router } = renderApp("/runs");
    await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
    expect(router.state.location.search).toBe("?next=%2Fruns");
  });
});

describe("signup", () => {
  test("validates locally, then shows the invite code field on INVITE_REQUIRED", async () => {
    let attempts = 0;
    const mock = mockApi({
      "GET /api/v1/auth/me": apiError(401, "UNAUTHENTICATED"),
      "POST /api/v1/auth/signup": (call) => {
        attempts += 1;
        const body = call.body as { invite_code?: string | null };
        if (body.invite_code !== "let-me-in")
          return apiError(403, "INVITE_REQUIRED", "Invite code required");
        return new Response(JSON.stringify({ user: makeUser(["buyer", "developer"]) }), {
          status: 201,
        });
      },
      "GET /api/v1/catalog/agents": { items: [], next_cursor: null },
      "GET /api/v1/catalog/categories": { items: [] },
      "GET /api/v1/input-requests": { items: [], next_cursor: null },
    });
    const { router } = renderApp("/signup");
    await screen.findByRole("heading", { name: "Create your account" });

    fill("Password", "short");
    fireEvent.click(screen.getByRole("checkbox", { name: /Buyer/ }));
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("Use at least 10 characters.")).toBeTruthy();
    expect(screen.getByText("Choose at least one role.")).toBeTruthy();
    expect(attempts).toBe(0);

    fill("Email", "new@demo.local");
    fill("Display name", "New Person");
    fill("Password", "long-enough-password");
    fireEvent.click(screen.getByRole("checkbox", { name: /Buyer/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /Developer/ }));
    expect(screen.queryByLabelText("Invite code")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));

    const invite = await screen.findByLabelText("Invite code");
    fireEvent.change(invite, { target: { value: "let-me-in" } });
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/marketplace"));
    expect(mock.find("POST", "/api/v1/auth/signup").at(-1)!.body).toEqual({
      email: "new@demo.local",
      display_name: "New Person",
      password: "long-enough-password",
      roles: ["buyer", "developer"],
      invite_code: "let-me-in",
    });
  });

  test("EMAIL_TAKEN shows under the email field", async () => {
    mockApi({
      "GET /api/v1/auth/me": apiError(401, "UNAUTHENTICATED"),
      "POST /api/v1/auth/signup": apiError(409, "EMAIL_TAKEN", "This email is already registered"),
    });
    renderApp("/signup");
    await screen.findByRole("heading", { name: "Create your account" });
    fill("Email", "taken@demo.local");
    fill("Display name", "Someone");
    fill("Password", "long-enough-password");
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("This email is already registered")).toBeTruthy();
  });
});

describe("layout and areas", () => {
  const common = {
    "GET /api/v1/input-requests": { items: [], next_cursor: null },
    "GET /api/v1/catalog/agents": { items: [], next_cursor: null },
    "GET /api/v1/catalog/categories": { items: [] },
    "GET /api/v1/developer/agents": { items: [], next_cursor: null },
  };

  test("/ sends a buyer to the marketplace", async () => {
    mockApi({ ...common, "GET /api/v1/auth/me": { user: makeUser(["buyer"]) } });
    const { router } = renderApp("/");
    await waitFor(() => expect(router.state.location.pathname).toBe("/marketplace"));
  });

  test("/ sends a developer-only user to /developer and an admin-only user to /admin", async () => {
    mockApi({ ...common, "GET /api/v1/auth/me": { user: makeUser(["developer"]) } });
    const dev = renderApp("/");
    await waitFor(() => expect(dev.router.state.location.pathname).toBe("/developer"));
    dev.unmount();

    mockApi({ ...common, "GET /api/v1/auth/me": { user: makeUser(["admin"]) } });
    const admin = renderApp("/");
    await waitFor(() => expect(admin.router.state.location.pathname).toBe("/admin"));
  });

  test("the area switcher shows only the user's areas and switches between them", async () => {
    mockApi({ ...common, "GET /api/v1/auth/me": { user: makeUser(["buyer", "developer"]) } });
    const { router } = renderApp("/marketplace");
    const areas = await screen.findByRole("navigation", { name: "Areas" });
    const links = within(areas)
      .getAllByRole("link")
      .map((l) => l.textContent);
    expect(links).toEqual(["Console", "Developer"]);
    expect(within(areas).getByRole("link", { name: "Console" }).getAttribute("aria-current")).toBe(
      "page",
    );
    expect(screen.getByRole("navigation", { name: "Console navigation" })).toBeTruthy();

    fireEvent.click(within(areas).getByRole("link", { name: "Developer" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/developer"));
    expect(await screen.findByRole("navigation", { name: "Developer navigation" })).toBeTruthy();
  });

  test("a buyer-only user sees no Developer area and is blocked from it", async () => {
    mockApi({ ...common, "GET /api/v1/auth/me": { user: makeUser(["buyer"]) } });
    renderApp("/developer");
    expect(await screen.findByText("No access to the Developer area")).toBeTruthy();
    const areas = screen.getByRole("navigation", { name: "Areas" });
    expect(within(areas).queryByRole("link", { name: "Developer" })).toBeNull();
  });

  test("only buyers get the approvals bell", async () => {
    mockApi({ ...common, "GET /api/v1/auth/me": { user: makeUser(["developer"]) } });
    renderApp("/developer");
    await screen.findByRole("navigation", { name: "Areas" });
    expect(screen.queryByRole("link", { name: /^Approvals,/ })).toBeNull();
  });

  test("sign out posts logout and returns to /login", async () => {
    let signedIn = true;
    const mock = mockApi({
      ...common,
      "GET /api/v1/auth/me": () =>
        signedIn ? { user: makeUser(["buyer"]) } : apiError(401, "UNAUTHENTICATED"),
      "POST /api/v1/auth/logout": () => {
        signedIn = false;
        return null;
      },
    });
    const { router } = renderApp("/marketplace");
    fireEvent.click(await screen.findByRole("button", { name: /Demo User/ }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Sign out" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
    expect(mock.find("POST", "/api/v1/auth/logout")).toHaveLength(1);
  });
});
