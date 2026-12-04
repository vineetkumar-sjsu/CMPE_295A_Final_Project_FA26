import createClient, { type Middleware } from "openapi-fetch";

import { ApiError } from "./errors";
import type { paths } from "./schema";

/**
 * The single control-api client (docs/plan/08 §1).
 *
 * The generated `paths` already include the `/api/v1` prefix (the OpenAPI document is exported
 * from the whole app), so the base URL is the page origin rather than `/api/v1`; every request
 * still goes to `/api/v1/...` on the same origin.
 */

export const CSRF_COOKIE = "am_csrf";
export const CSRF_HEADER = "X-CSRF-Token";
const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export function readCookie(name: string, cookieString: string = document.cookie): string | null {
  for (const part of cookieString.split(";")) {
    const [rawKey, ...rest] = part.trim().split("=");
    if (rawKey === name) return decodeURIComponent(rest.join("="));
  }
  return null;
}

/** Adds `X-CSRF-Token` (from the `am_csrf` cookie) to POST/PUT/PATCH/DELETE requests. */
export const csrfMiddleware: Middleware = {
  onRequest({ request }) {
    if (UNSAFE_METHODS.has(request.method.toUpperCase())) {
      const token = readCookie(CSRF_COOKIE);
      if (token) request.headers.set(CSRF_HEADER, token);
    }
    return request;
  },
};

export function loginPath(next: string): string {
  return next && next !== "/" ? `/login?next=${encodeURIComponent(next)}` : "/login";
}

/** Requests whose 401 means "wrong credentials", not "signed out". */
const NO_REDIRECT_ON_401 = new Set([
  "/api/v1/auth/login",
  "/api/v1/auth/signup",
  "/api/v1/auth/cli-token",
]);

/** Pages where a 401 is expected and must not redirect. */
export const PUBLIC_PATHS = new Set(["/login", "/signup"]);

type UnauthorizedHandler = () => void;

function defaultUnauthorizedHandler(): void {
  const { pathname, search } = window.location;
  if (PUBLIC_PATHS.has(pathname)) return;
  window.location.assign(loginPath(pathname + search));
}

let unauthorizedHandler: UnauthorizedHandler = defaultUnauthorizedHandler;

/** The app replaces the full-page redirect with a router navigation (see `router.tsx`). */
export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  unauthorizedHandler = handler ?? defaultUnauthorizedHandler;
}

/** On `401`, redirect to `/login?next=<current path>`. */
export const unauthorizedMiddleware: Middleware = {
  onResponse({ request, response }) {
    if (response.status === 401 && !NO_REDIRECT_ON_401.has(new URL(request.url).pathname)) {
      unauthorizedHandler();
    }
    return response;
  },
};

export const api = createClient<paths>({
  baseUrl: window.location.origin,
  credentials: "include",
  // Resolve fetch at call time so tests can stub globalThis.fetch.
  fetch: (request) => globalThis.fetch(request),
});
api.use(csrfMiddleware, unauthorizedMiddleware);

type ClientResult<T> = { data?: T; error?: unknown; response: Response };

/** Awaits an openapi-fetch call and returns its data, throwing `ApiError` for non-2xx. */
export async function unwrap<T>(call: Promise<ClientResult<T>>): Promise<T> {
  const { data, error, response } = await call;
  if (!response.ok) throw ApiError.from(error, response.status);
  return data as T;
}
