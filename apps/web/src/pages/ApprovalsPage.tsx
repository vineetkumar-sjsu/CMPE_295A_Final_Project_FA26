import { Link, useParams, useSearchParams } from "react-router";

import type { InputRequest } from "../api/types";
import { ApprovalCard } from "../components/ApprovalCard";
import { ErrorBanner } from "../components/ErrorBanner";
import { Tabs } from "../components/Tabs";
import { EmptyState, PageHeader, Spinner } from "../components/ui";
import { useInputRequest, useInputRequests } from "../features/approvals/hooks";

const TABS = [
  { id: "open", label: "Open" },
  { id: "history", label: "History" },
];

const newestFirst = (a: InputRequest, b: InputRequest) => b.created_at.localeCompare(a.created_at);

function CardList({ items, empty }: { items: InputRequest[]; empty: string }) {
  if (items.length === 0) return <EmptyState>{empty}</EmptyState>;
  return (
    <ul className="space-y-4">
      {items.map((r) => (
        <li key={r.id}>
          <ApprovalCard request={r} showRunLink />
        </li>
      ))}
    </ul>
  );
}

function OpenTab() {
  const open = useInputRequests("open", { poll: true });
  if (open.isPending) return <Spinner />;
  if (open.isError) return <ErrorBanner error={open.error} />;
  return (
    <CardList
      items={[...open.data.items].sort(newestFirst)}
      empty="Nothing needs your attention right now."
    />
  );
}

function HistoryTab() {
  const answered = useInputRequests("answered");
  const expired = useInputRequests("expired");
  const cancelled = useInputRequests("cancelled");
  const queries = [answered, expired, cancelled];
  if (queries.some((q) => q.isPending)) return <Spinner />;
  const error = queries.find((q) => q.isError)?.error;
  if (error) return <ErrorBanner error={error} />;
  const items = queries.flatMap((q) => q.data?.items ?? []).sort(newestFirst);
  return <CardList items={items} empty="No answered or expired requests yet." />;
}

/** `/approvals`: inbox of open input requests, newest first; History tab (08 §2). */
export function ApprovalsPage() {
  const [search, setSearch] = useSearchParams();
  const tab = search.get("tab") === "history" ? "history" : "open";
  return (
    <>
      <PageHeader title="Approvals" subtitle="Questions and approvals from your agents." />
      <Tabs
        label="Approvals"
        tabs={TABS}
        value={tab}
        onChange={(t) => setSearch(t === "open" ? {} : { tab: t }, { replace: true })}
      >
        {tab === "open" ? <OpenTab /> : <HistoryTab />}
      </Tabs>
    </>
  );
}

/** `/approvals/:id`: a single ApprovalCard (the target of email links) with a link to the run. */
export function ApprovalPage() {
  const { id } = useParams();
  const request = useInputRequest(id);
  return (
    <>
      <PageHeader
        title="Approval"
        actions={
          <Link to="/approvals" className="text-sm text-blue-800 underline">
            All approvals
          </Link>
        }
      />
      {request.isPending ? (
        <Spinner />
      ) : request.isError ? (
        <ErrorBanner error={request.error} title="Could not load this request" />
      ) : (
        <ApprovalCard request={request.data} showRunLink />
      )}
    </>
  );
}
