import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, NavLink, Navigate, Outlet, useLocation, useNavigate } from "react-router";

import { loginPath } from "../api/client";
import type { Role, User } from "../api/types";
import { useOpenApprovalsCount } from "../features/approvals/hooks";
import { hasRole, useLogout, useMe } from "../features/auth/hooks";
import { ErrorBanner } from "./ErrorBanner";
import { Spinner, buttonClass } from "./ui";

/** Decorative logo: three stacked bars in the brand colours. */
function BrandMark({ size = "size-6" }: { size?: string }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" className={size}>
      <rect x="2" y="3" width="20" height="5" rx="2.5" fill="var(--color-blue-400)" />
      <rect x="2" y="10" width="14" height="5" rx="2.5" fill="var(--color-green-400)" />
      <rect x="2" y="17" width="8" height="5" rx="2.5" fill="var(--color-amber-400)" />
    </svg>
  );
}

export type Area = "console" | "developer" | "admin";

interface AreaDef {
  id: Area;
  label: string;
  role: Role;
  home: string;
  nav: { to: string; label: string; end?: boolean }[];
}

export const AREAS: AreaDef[] = [
  {
    id: "console",
    label: "Console",
    role: "buyer",
    home: "/marketplace",
    nav: [
      { to: "/marketplace", label: "Marketplace" },
      { to: "/installations", label: "Installations" },
      { to: "/runs", label: "Runs" },
      { to: "/approvals", label: "Approvals" },
      { to: "/connections", label: "Connections" },
      { to: "/usage", label: "Usage" },
      { to: "/audit", label: "Audit log" },
    ],
  },
  {
    id: "developer",
    label: "Developer",
    role: "developer",
    home: "/developer",
    nav: [
      { to: "/developer", label: "My agents", end: true },
      { to: "/developer/tokens", label: "API tokens" },
    ],
  },
  {
    id: "admin",
    label: "Admin",
    role: "admin",
    home: "/admin",
    nav: [{ to: "/admin", label: "Overview", end: true }],
  },
];

export function areaForPath(pathname: string): Area {
  if (pathname === "/developer" || pathname.startsWith("/developer/")) return "developer";
  if (pathname === "/admin" || pathname.startsWith("/admin/")) return "admin";
  return "console";
}

const navLinkClass = ({ isActive }: { isActive: boolean }) =>
  `block rounded-lg px-3 py-2 text-sm font-medium whitespace-nowrap transition-colors ${
    isActive
      ? "bg-white text-blue-800 shadow-[inset_3px_0_0_var(--color-blue-600),0_1px_3px_rgb(30_27_75/0.08)]"
      : "text-gray-700 hover:bg-blue-100/60 hover:text-blue-900"
  }`;

function ApprovalsBell() {
  const { data } = useOpenApprovalsCount(true);
  const count = data?.count ?? 0;
  const text = data?.more ? `${count}+` : String(count);
  return (
    <Link
      to="/approvals"
      aria-label={`Approvals, ${text} open`}
      className="relative inline-flex size-9 items-center justify-center rounded-lg text-blue-100 hover:bg-white/10 hover:text-white"
    >
      <svg
        aria-hidden="true"
        viewBox="0 0 24 24"
        className="size-5"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
      >
        <path d="M15 17h5l-1.4-1.4A2 2 0 0 1 18 14.2V11a6 6 0 1 0-12 0v3.2a2 2 0 0 1-.6 1.4L4 17h5m6 0v1a3 3 0 1 1-6 0v-1m6 0H9" />
      </svg>
      {count > 0 && (
        <span
          data-testid="approvals-count"
          className="absolute -top-1 -right-1 min-w-5 rounded-full bg-amber-400 px-1 text-center text-xs leading-5 font-bold text-gray-950 ring-2 ring-ink"
        >
          {text}
        </span>
      )}
    </Link>
  );
}

function UserMenu({ user }: { user: User }) {
  const [open, setOpen] = useState(false);
  const logout = useLogout();
  const navigate = useNavigate();
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="inline-flex max-w-48 items-center gap-2 rounded-lg px-2 py-1.5 text-sm font-medium text-white hover:bg-white/10"
      >
        <span
          aria-hidden="true"
          className="inline-flex size-7 shrink-0 items-center justify-center rounded-full bg-blue-400 text-xs font-bold text-ink"
        >
          {user.display_name.slice(0, 1).toUpperCase()}
        </span>
        <span className="truncate">{user.display_name}</span>
        <span aria-hidden="true">▾</span>
      </button>
      {open && (
        <div
          role="menu"
          className="absolute right-0 z-40 mt-1 w-56 rounded-xl border border-gray-200 bg-white p-1 shadow-lg shadow-blue-950/10"
        >
          <p className="truncate px-3 py-2 text-xs text-gray-700">{user.email}</p>
          <button
            type="button"
            role="menuitem"
            onClick={() =>
              logout.mutate(undefined, { onSettled: () => navigate("/login", { replace: true }) })
            }
            className="block w-full rounded-lg px-3 py-2 text-left text-sm text-gray-900 hover:bg-blue-50"
          >
            Sign out
          </button>
        </div>
      )}
    </div>
  );
}

/** Signed-in shell: top bar (logo, area switcher, approvals bell, user menu), left nav, content. */
export function AppLayout() {
  const { data: user } = useMe();
  const { pathname } = useLocation();
  if (!user) return null;
  const area = areaForPath(pathname);
  const areas = AREAS.filter((a) => hasRole(user, a.role));
  const current = AREAS.find((a) => a.id === area)!;

  return (
    <div className="min-h-screen bg-canvas">
      <a
        href="#main"
        className="sr-only z-50 rounded bg-white px-3 py-2 focus:not-sr-only focus:absolute focus:top-2 focus:left-2"
      >
        Skip to content
      </a>
      <header className="on-ink bg-ink text-white shadow-md shadow-blue-950/20">
        <div className="mx-auto flex max-w-[1200px] flex-wrap items-center gap-x-5 gap-y-2 px-4 py-2.5">
          <Link
            to="/"
            className="flex items-center gap-2 text-lg font-bold tracking-tight text-white"
          >
            <BrandMark />
            AgentMkt
          </Link>
          <nav aria-label="Areas" className="flex flex-1 gap-1">
            {areas.map((a) => (
              <Link
                key={a.id}
                to={a.home}
                aria-current={a.id === area ? "page" : undefined}
                className={`rounded-lg px-3 py-1.5 text-sm font-medium transition-colors ${
                  a.id === area
                    ? "bg-white/15 text-white ring-1 ring-white/25 ring-inset"
                    : "text-blue-100 hover:bg-white/10 hover:text-white"
                }`}
              >
                {a.label}
              </Link>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-2">
            {hasRole(user, "buyer") && <ApprovalsBell />}
            <UserMenu user={user} />
          </div>
        </div>
      </header>
      <div className="mx-auto flex max-w-[1200px] flex-col gap-4 px-4 py-4 md:flex-row md:gap-8 md:py-6">
        {hasRole(user, current.role) && (
          <nav aria-label={`${current.label} navigation`} className="md:w-48 md:shrink-0">
            <ul className="flex gap-1 overflow-x-auto md:flex-col">
              {current.nav.map((item) => (
                <li key={item.to}>
                  <NavLink to={item.to} end={item.end} className={navLinkClass}>
                    {item.label}
                  </NavLink>
                </li>
              ))}
            </ul>
          </nav>
        )}
        <main id="main" tabIndex={-1} className="min-w-0 flex-1">
          <Outlet />
        </main>
      </div>
    </div>
  );
}

/** Loads `["me"]`; redirects to `/login?next=…` when signed out. */
export function RequireAuth({ children }: { children: ReactNode }) {
  const me = useMe();
  const location = useLocation();
  if (me.isPending) return <Spinner />;
  if (me.isError) return <ErrorBanner error={me.error} title="Could not load your account" />;
  if (!me.data) return <Navigate to={loginPath(location.pathname + location.search)} replace />;
  return <>{children}</>;
}

/** Role gate for an area's routes. */
export function RequireRole({ role }: { role: Role }) {
  const { data: user } = useMe();
  if (!hasRole(user, role)) {
    const label = AREAS.find((a) => a.role === role)?.label ?? role;
    return (
      <div
        role="alert"
        className="rounded-lg border border-amber-300 bg-amber-50 p-6 text-sm text-amber-950"
      >
        <h1 className="text-lg font-semibold">No access to the {label} area</h1>
        <p className="mt-1">Your account does not have the {role} role.</p>
        <Link to="/" className={buttonClass("secondary", "mt-4")}>
          Go to your home page
        </Link>
      </div>
    );
  }
  return <Outlet />;
}

/** Centered shell for /login and /signup. */
export function PublicLayout({ children }: { children: ReactNode }) {
  return (
    <div className="on-ink flex min-h-screen items-start justify-center bg-ink px-4 py-12">
      <main id="main" className="w-full max-w-md">
        <p className="mb-2 flex items-center justify-center gap-2.5 text-2xl font-bold tracking-tight text-white">
          <BrandMark size="size-8" />
          AgentMkt
        </p>
        <p className="mb-6 text-center text-sm text-blue-200">
          Hire AI agents for your business, with you approving what matters.
        </p>
        <div className="rounded-2xl bg-white p-6 shadow-xl shadow-black/30">{children}</div>
      </main>
    </div>
  );
}
