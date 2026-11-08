import { describe, expect, test, vi } from "vitest";

import { apiError, json, mockApi } from "../test/utils";
import { CSRF_HEADER, api, loginPath, readCookie, setUnauthorizedHandler, unwrap } from "./client";
import { ApiError } from "./errors";

describe("CSRF middleware", () => {
  const unsafeCalls = {
    POST: () => api.POST("/api/v1/runs/{run_id}/cancel", { params: { path: { run_id: "r1" } } }),
    PUT: () =>
      api.PUT("/api/v1/installations/{installation_id}/policy", {
        params: { path: { installation_id: "i1" } },
        body: { policy: { timezone: "UTC" } },
      }),
    PATCH: () =>
      api.PATCH("/api/v1/installations/{installation_id}", {
        params: { path: { installation_id: "i1" } },
        body: { config: {} },
      }),
    DELETE: () =>
      api.DELETE("/api/v1/auth/tokens/{token_id}", { params: { path: { token_id: "t1" } } }),
  };

  test.each(Object.keys(unsafeCalls) as (keyof typeof unsafeCalls)[])(
    "adds X-CSRF-Token from the am_csrf cookie to %s",
    async (method) => {
      document.cookie = "am_csrf=csrf-token-1; path=/";
      const mock = mockApi({
        "POST /api/v1/runs/r1/cancel": json({}),
        "PUT /api/v1/installations/i1/policy": json({}),
        "PATCH /api/v1/installations/i1": json({}),
        "DELETE /api/v1/auth/tokens/t1": null,
      });
      await unsafeCalls[method]();
      expect(mock.calls[0]!.method).toBe(method);
      expect(mock.calls[0]!.headers.get(CSRF_HEADER)).toBe("csrf-token-1");
    },
  );

  test("does not add the header to GET requests", async () => {
    document.cookie = "am_csrf=csrf-token-1; path=/";
    const mock = mockApi({ "GET /api/v1/tools": { items: [] } });
    await api.GET("/api/v1/tools");
    expect(mock.calls[0]!.headers.get(CSRF_HEADER)).toBeNull();
  });

  test("sends no header when the cookie is missing", async () => {
    const mock = mockApi({ "POST /api/v1/auth/logout": null });
    await api.POST("/api/v1/auth/logout");
    expect(mock.calls[0]!.headers.get(CSRF_HEADER)).toBeNull();
  });

  test("readCookie decodes values and ignores other cookies", () => {
    expect(readCookie("am_csrf", "a=1; am_csrf=x%3Dy; b=2")).toBe("x=y");
    expect(readCookie("am_csrf", "a=1")).toBeNull();
  });
});

describe("401 handling", () => {
  test("calls the unauthorized handler on 401", async () => {
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    mockApi({ "GET /api/v1/installations": apiError(401, "UNAUTHENTICATED") });
    await expect(unwrap(api.GET("/api/v1/installations"))).rejects.toBeInstanceOf(ApiError);
    expect(handler).toHaveBeenCalledTimes(1);
  });

  test("does not redirect when the login itself returns 401", async () => {
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    mockApi({ "POST /api/v1/auth/login": apiError(401, "INVALID_CREDENTIALS") });
    await expect(
      unwrap(api.POST("/api/v1/auth/login", { body: { email: "a@b.c", password: "x" } })),
    ).rejects.toMatchObject({ code: "INVALID_CREDENTIALS", requestId: "req-123" });
    expect(handler).not.toHaveBeenCalled();
  });

  test("loginPath encodes next", () => {
    expect(loginPath("/runs/1?x=1")).toBe("/login?next=%2Fruns%2F1%3Fx%3D1");
    expect(loginPath("/")).toBe("/login");
  });
});

describe("ApiError", () => {
  test("parses the error envelope and field errors", async () => {
    mockApi({
      "POST /api/v1/installations": apiError(422, "CONFIG_INVALID", "bad config", {
        errors: [{ path: "/max_tickets", message: "too big" }],
      }),
    });
    const error = await unwrap(
      api.POST("/api/v1/installations", {
        body: { agent_slug: "a", mode: "configurable", approved_permissions: [] },
      }),
    ).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    const e = error as ApiError;
    expect(e.status).toBe(422);
    expect(e.code).toBe("CONFIG_INVALID");
    expect(e.fieldErrors).toEqual([{ path: "/max_tickets", message: "too big" }]);
  });

  test("falls back for non-envelope bodies", () => {
    const e = ApiError.from("oops", 502);
    expect(e.code).toBe("INTERNAL");
    expect(e.message).toBe("HTTP 502");
  });
});
