import { useId, useState } from "react";
import { Link, useSearchParams } from "react-router";

import { ErrorBanner } from "../components/ErrorBanner";
import { Badge, Button, EmptyState, PageHeader, Spinner, inputClass } from "../components/ui";
import { useAudit, type AuditParams } from "../features/usage/hooks";
import { formatDateTime } from "../lib/format";
import { useDebounced } from "../lib/misc";

/** Common audit actions for the filter (free text is also accepted). */
export const AUDIT_ACTIONS = [
  "tool.call",
  "run.create",
  "run.cancel",
  "run.state_changed",
  "input_request.create",
  "input_request.answer",
  "installation.create",
  "installation.update",
  "installation.pause",
  "installation.resume",
  "installation.delete",
  "policy.update",
  "connection.create",
  "connection.delete",
  "schedule.create",
  "webhook.create",
  "webhook.received",
  "knowledge.upload",
  "user.login",
];

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const th = "px-3 py-2";

function outcomeTone(outcome: string) {
  if (outcome === "ok") return "green" as const;
  if (outcome === "denied" || outcome === "error") return "red" as const;
  return "gray" as const;
}

/** `/audit` (P2): audit table with filters (action, run id, date) (08 §2). */
export function AuditPage() {
  const [search, setSearch] = useSearchParams();
  const ids = { action: useId(), run: useId(), from: useId(), to: useId(), list: useId() };
  const [runText, setRunText] = useState(search.get("run_id") ?? "");
  const runId = useDebounced(runText.trim(), 300);
  const runInvalid = runId !== "" && !UUID.test(runId);

  const params: AuditParams = {};
  const action = search.get("action") ?? "";
  const from = search.get("from") ?? "";
  const to = search.get("to") ?? "";
  if (action) params.action = action;
  if (from) params.from = from;
  if (to) params.to = to;
  if (runId && !runInvalid) params.run_id = runId;
  const audit = useAudit(params);
  const items = audit.data?.pages.flatMap((p) => p.items) ?? [];

  function setParam(key: string, value: string) {
    setSearch(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (value) next.set(key, value);
        else next.delete(key);
        return next;
      },
      { replace: true },
    );
  }

  return (
    <>
      <PageHeader title="Audit log" subtitle="Everything agents and people did in your account." />
      <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div>
          <label htmlFor={ids.action} className="mb-1 block text-sm font-medium text-gray-900">
            Action
          </label>
          <input
            id={ids.action}
            list={ids.list}
            className={inputClass}
            value={action}
            placeholder="Any action"
            onChange={(e) => setParam("action", e.target.value.trim())}
          />
          <datalist id={ids.list}>
            {AUDIT_ACTIONS.map((a) => (
              <option key={a} value={a} />
            ))}
          </datalist>
        </div>
        <div>
          <label htmlFor={ids.run} className="mb-1 block text-sm font-medium text-gray-900">
            Run id
          </label>
          <input
            id={ids.run}
            className={`${inputClass} font-mono`}
            value={runText}
            placeholder="Any run"
            aria-invalid={runInvalid ? true : undefined}
            aria-describedby={runInvalid ? `${ids.run}-error` : undefined}
            onChange={(e) => {
              setRunText(e.target.value);
              setParam("run_id", e.target.value.trim());
            }}
          />
          {runInvalid && (
            <p id={`${ids.run}-error`} className="mt-1 text-sm text-red-800">
              Enter a full run id
            </p>
          )}
        </div>
        <div>
          <label htmlFor={ids.from} className="mb-1 block text-sm font-medium text-gray-900">
            From
          </label>
          <input
            id={ids.from}
            type="date"
            className={inputClass}
            value={from}
            onChange={(e) => setParam("from", e.target.value)}
          />
        </div>
        <div>
          <label htmlFor={ids.to} className="mb-1 block text-sm font-medium text-gray-900">
            To
          </label>
          <input
            id={ids.to}
            type="date"
            className={inputClass}
            value={to}
            onChange={(e) => setParam("to", e.target.value)}
          />
        </div>
      </div>
      <ErrorBanner error={audit.error} />
      {audit.isPending ? (
        <Spinner />
      ) : items.length === 0 ? (
        <EmptyState>No audit events match these filters.</EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-gray-200 bg-white">
          <table className="w-full text-left text-sm">
            <caption className="sr-only">Audit events</caption>
            <thead className="bg-blue-50 text-xs font-semibold text-blue-950">
              <tr>
                <th scope="col" className={th}>
                  Time
                </th>
                <th scope="col" className={th}>
                  Action
                </th>
                <th scope="col" className={th}>
                  Outcome
                </th>
                <th scope="col" className={th}>
                  Actor
                </th>
                <th scope="col" className={th}>
                  Target
                </th>
                <th scope="col" className={th}>
                  Run
                </th>
                <th scope="col" className={th}>
                  Details
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {items.map((e) => (
                <tr key={e.id} className="align-top">
                  <td className="px-3 py-2 whitespace-nowrap">{formatDateTime(e.created_at)}</td>
                  <td className="px-3 py-2 font-mono text-xs">{e.action}</td>
                  <td className="px-3 py-2">
                    <Badge tone={outcomeTone(e.outcome)}>{e.outcome}</Badge>
                  </td>
                  <td className="px-3 py-2 text-xs">
                    {e.actor_type}
                    <span className="block font-mono break-all text-gray-700">{e.actor_id}</span>
                  </td>
                  <td className="px-3 py-2 text-xs">
                    {e.target_type}
                    <span className="block font-mono break-all text-gray-700">{e.target_id}</span>
                  </td>
                  <td className="px-3 py-2 text-xs">
                    {e.run_id ? (
                      <Link to={`/runs/${e.run_id}`} className="font-mono text-blue-800 underline">
                        {e.run_id.slice(0, 8)} <span className="sr-only">(open run)</span>
                      </Link>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className="px-3 py-2">
                    {Object.keys(e.details).length > 0 ? (
                      <details>
                        <summary className="cursor-pointer text-xs text-blue-800">Show</summary>
                        <pre className="mt-1 max-w-md overflow-x-auto text-xs whitespace-pre-wrap">
                          {JSON.stringify(e.details, null, 2)}
                        </pre>
                      </details>
                    ) : (
                      "—"
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {audit.hasNextPage && (
        <div className="mt-4 text-center">
          <Button onClick={() => void audit.fetchNextPage()} disabled={audit.isFetchingNextPage}>
            {audit.isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        </div>
      )}
    </>
  );
}
