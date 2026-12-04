import { Link, Navigate } from "react-router";

import { PageHeader, buttonClass } from "../components/ui";
import { homePathFor, useMe } from "../features/auth/hooks";

/** `/`: buyer → /marketplace, developer-only → /developer, admin-only → /admin (08 §2). */
export function HomeRedirect() {
  const { data: user } = useMe();
  if (!user) return null;
  return <Navigate to={homePathFor(user)} replace />;
}

/** `/admin`: the Admin area screens arrive in Phase 3 (P3-SP tasks). */
export function AdminOverviewPage() {
  return (
    <>
      <PageHeader title="Admin" subtitle="Platform overview" />
      <p className="text-sm text-gray-800">
        The admin screens (overview numbers, reports, agent listing) are part of Phase 3.
      </p>
    </>
  );
}

export function NotFoundPage() {
  return (
    <div className="py-10">
      <h1 className="text-2xl font-semibold text-gray-950">Page not found</h1>
      <p className="mt-2 text-sm text-gray-800">The page you are looking for does not exist.</p>
      <Link to="/" className={buttonClass("secondary", "mt-4")}>
        Go to your home page
      </Link>
    </div>
  );
}
