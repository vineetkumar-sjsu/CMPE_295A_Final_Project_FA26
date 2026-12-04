import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { RouterProvider, createMemoryRouter } from "react-router";
import { vi } from "vitest";

import type { User } from "../api/types";
import { ToastProvider } from "../components/Toast";
import { installUnauthorizedRedirect, routes } from "../router";

export interface Call {
  method: string;
  path: string;
  url: URL;
  headers: Headers;
  body: unknown;
}

export type HandlerResult = Response | object | string | null | undefined;
export type Handler = HandlerResult | ((call: Call) => HandlerResult | Promise<HandlerResult>);

export function json(body: unknown, status = 200): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

export function apiError(status: number, code: string, message = code, details = {}): Response {
  return json({ error: { code, message, details, request_id: "req-123" } }, status);
}

/**
 * Stubs `fetch` with handlers keyed by `"METHOD /path"` (query string ignored). A handler may be
 * a value (served as JSON 200), a Response, or a function of the call. Unknown routes → 404.
 */
export function mockApi(handlers: Record<string, Handler>) {
  const calls: Call[] = [];
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const request = input instanceof Request ? input : new Request(String(input), init);
    const url = new URL(request.url);
    const text = request.method === "GET" ? "" : await request.clone().text();
    let body: unknown = text;
    try {
      body = text ? JSON.parse(text) : undefined;
    } catch {
      // keep raw text
    }
    const call: Call = {
      method: request.method,
      path: url.pathname,
      url,
      headers: request.headers,
      body,
    };
    calls.push(call);
    const handler = handlers[`${request.method} ${url.pathname}`];
    if (handler === undefined)
      return apiError(404, "NOT_FOUND", `No mock for ${request.method} ${url.pathname}`);
    const result = typeof handler === "function" ? await handler(call) : handler;
    // Clone so a Response given as a static handler can be served more than once.
    if (result instanceof Response) return result.clone();
    if (typeof result === "string")
      return new Response(result, { headers: { "Content-Type": "text/plain" } });
    if (result === null) return new Response(null, { status: 204 });
    return json(result);
  });
  return {
    calls,
    spy,
    find: (method: string, path: string) =>
      calls.filter((c) => c.method === method && c.path === path),
  };
}

export function makeUser(roles: User["roles"], overrides: Partial<User> = {}): User {
  return {
    id: "00000000-0000-4000-8000-000000000001",
    email: "user@demo.local",
    display_name: "Demo User",
    roles,
    tenant_id: "00000000-0000-4000-8000-0000000000aa",
    created_at: "2026-12-01T10:00:00Z",
    ...overrides,
  };
}

export function testQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { retry: false } },
  });
}

/** Renders the whole app at `path` with a memory router. */
export function renderApp(path: string) {
  const queryClient = testQueryClient();
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  installUnauthorizedRedirect(router, queryClient);
  const utils = render(
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <RouterProvider router={router} />
      </ToastProvider>
    </QueryClientProvider>,
  );
  return { ...utils, router, queryClient };
}

/** Renders a component with query + toast providers inside a memory router. */
export function renderWithProviders(ui: ReactElement, { path = "/" }: { path?: string } = {}) {
  const queryClient = testQueryClient();
  const router = createMemoryRouter([{ path: "*", element: ui }], { initialEntries: [path] });
  const utils = render(
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <RouterProvider router={router} />
      </ToastProvider>
    </QueryClientProvider>,
  );
  return { ...utils, router, queryClient };
}

type Listener = (event: MessageEvent<string>) => void;

/** Controllable EventSource double (`vi.stubGlobal("EventSource", FakeEventSource)`). */
export class FakeEventSource {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  static instances: FakeEventSource[] = [];

  url: string;
  readyState = FakeEventSource.CONNECTING;
  onerror: ((event: Event) => void) | null = null;
  closed = false;
  private listeners = new Map<string, Listener[]>();

  constructor(url: string) {
    this.url = url;
    FakeEventSource.instances.push(this);
  }

  static reset() {
    FakeEventSource.instances = [];
  }

  static get last(): FakeEventSource {
    const last = FakeEventSource.instances[FakeEventSource.instances.length - 1];
    if (!last) throw new Error("no EventSource created");
    return last;
  }

  addEventListener(type: string, listener: Listener) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
  }

  removeEventListener(type: string, listener: Listener) {
    this.listeners.set(
      type,
      (this.listeners.get(type) ?? []).filter((l) => l !== listener),
    );
  }

  close() {
    this.closed = true;
    this.readyState = FakeEventSource.CLOSED;
  }

  /** Server → client message. */
  emit(type: string, data: unknown) {
    this.readyState = FakeEventSource.OPEN;
    const event = new MessageEvent(type, { data: JSON.stringify(data) });
    for (const l of this.listeners.get(type) ?? []) l(event);
  }

  /** Connection failure; `fatal` = the browser gives up (HTTP error) instead of reconnecting. */
  fail(fatal = false) {
    this.readyState = fatal ? FakeEventSource.CLOSED : FakeEventSource.CONNECTING;
    this.onerror?.(new Event("error"));
  }
}
