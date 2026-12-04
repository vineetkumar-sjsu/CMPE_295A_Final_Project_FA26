import type { QueryClient } from "@tanstack/react-query";
import type { RouteObject, createBrowserRouter } from "react-router";

import { PUBLIC_PATHS, loginPath, setUnauthorizedHandler } from "./api/client";
import { AppLayout, RequireAuth, RequireRole } from "./components/Layout";
import { PageHeader } from "./components/ui";
import { meKey } from "./features/auth/hooks";
import { LoginPage } from "./pages/LoginPage";
import { AdminOverviewPage, HomeRedirect, NotFoundPage } from "./pages/MiscPages";
import { SignupPage } from "./pages/SignupPage";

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
          { path: "/marketplace", element: <PageHeader title="Marketplace" /> },
          { path: "/installations", element: <PageHeader title="Installations" /> },
          { path: "/runs", element: <PageHeader title="Runs" /> },
          { path: "/approvals", element: <PageHeader title="Approvals" /> },
        ],
      },
      {
        element: <RequireRole role="developer" />,
        children: [
          { path: "/developer", element: <PageHeader title="My agents" /> },
          { path: "/developer/tokens", element: <PageHeader title="API tokens" /> },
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
