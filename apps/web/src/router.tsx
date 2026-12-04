import type { QueryClient } from "@tanstack/react-query";
import type { RouteObject, createBrowserRouter } from "react-router";

import { PUBLIC_PATHS, loginPath, setUnauthorizedHandler } from "./api/client";
import { AppLayout, RequireAuth, RequireRole } from "./components/Layout";
import { meKey } from "./features/auth/hooks";
import { AgentDetailPage } from "./pages/AgentDetailPage";
import { ApprovalPage, ApprovalsPage } from "./pages/ApprovalsPage";
import { AuditPage } from "./pages/AuditPage";
import { CertificationPage } from "./pages/CertificationPage";
import { ConnectionsPage } from "./pages/ConnectionsPage";
import {
  DeveloperAgentPage,
  DeveloperHomePage,
  DeveloperVersionPage,
} from "./pages/DeveloperPages";
import { InstallationPage } from "./pages/InstallationPage";
import { InstallationsPage } from "./pages/InstallationsPage";
import { InstallWizardPage } from "./pages/InstallWizardPage";
import { LoginPage } from "./pages/LoginPage";
import { MarketplacePage } from "./pages/MarketplacePage";
import { AdminOverviewPage, HomeRedirect, NotFoundPage } from "./pages/MiscPages";
import { RunPage } from "./pages/RunPage";
import { RunsPage } from "./pages/RunsPage";
import { SignupPage } from "./pages/SignupPage";
import { TokensPage } from "./pages/TokensPage";
import { UsagePage } from "./pages/UsagePage";

/** Every route of the SPA (08 §2). Exported for tests (`createMemoryRouter(routes)`). */
export const routes: RouteObject[] = [
  { path: "/login", element: <LoginPage /> },
  { path: "/signup", element: <SignupPage /> },
  {
    element: (
      <RequireAuth>
        <AppLayout />
      </RequireAuth>
    ),
    children: [
      { index: true, element: <HomeRedirect /> },
      {
        element: <RequireRole role="buyer" />,
        children: [
          { path: "/marketplace", element: <MarketplacePage /> },
          { path: "/marketplace/:slug", element: <AgentDetailPage /> },
          { path: "/marketplace/:slug/install", element: <InstallWizardPage /> },
          {
            path: "/marketplace/:slug/versions/:version/certification",
            element: <CertificationPage />,
          },
          { path: "/installations", element: <InstallationsPage /> },
          { path: "/installations/:id", element: <InstallationPage /> },
          { path: "/runs", element: <RunsPage /> },
          { path: "/runs/:id", element: <RunPage /> },
          { path: "/approvals", element: <ApprovalsPage /> },
          { path: "/approvals/:id", element: <ApprovalPage /> },
          { path: "/connections", element: <ConnectionsPage /> },
          { path: "/usage", element: <UsagePage /> },
          { path: "/audit", element: <AuditPage /> },
        ],
      },
      {
        element: <RequireRole role="developer" />,
        children: [
          { path: "/developer", element: <DeveloperHomePage /> },
          { path: "/developer/agents/:slug", element: <DeveloperAgentPage /> },
          { path: "/developer/versions/:id", element: <DeveloperVersionPage /> },
          { path: "/developer/tokens", element: <TokensPage /> },
        ],
      },
      {
        element: <RequireRole role="admin" />,
        children: [{ path: "/admin", element: <AdminOverviewPage /> }],
      },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
];

type AppRouter = ReturnType<typeof createBrowserRouter>;

/** On any 401 from the API, forget the user and go to `/login?next=<current path>`. */
export function installUnauthorizedRedirect(router: AppRouter, queryClient: QueryClient): void {
  setUnauthorizedHandler(() => {
    const { pathname, search } = router.state.location;
    if (PUBLIC_PATHS.has(pathname)) return;
    queryClient.setQueryData(meKey, null);
    void router.navigate(loginPath(pathname + search), { replace: true });
  });
}
