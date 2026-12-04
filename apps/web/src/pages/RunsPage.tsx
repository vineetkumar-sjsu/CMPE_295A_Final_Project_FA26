import { useId } from "react";
import { useSearchParams } from "react-router";

import { ErrorBanner } from "../components/ErrorBanner";
import { RunsTable } from "../components/RunsTable";
import { Button, PageHeader, Spinner, inputClass } from "../components/ui";
import { useInstallations } from "../features/installations/hooks";
import { RUN_STATES, TRIGGERS, useRuns, type RunListParams } from "../features/runs/hooks";
import { humanize } from "../lib/format";

/** `/runs`: filterable by installation, state and trigger, with a cost column (08 §2). */
export function RunsPage() {
  const [search, setSearch] = useSearchParams();
  const installations = useInstallations();
  const ids = { inst: useId(), state: useId(), trigger: useId() };
  const params: RunListParams = {};
  for (const key of ["installation_id", "state", "trigger"] as const) {
    const value = search.get(key);
    if (value) params[key] = value;
  }
  const runs = useRuns(params);
  const items = runs.data?.pages.flatMap((p) => p.items) ?? [];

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
      <PageHeader title="Runs" subtitle="Every run of your installed agents." />
      <div className="mb-4 grid gap-3 sm:grid-cols-3">
        <div>
          <label htmlFor={ids.inst} className="mb-1 block text-sm font-medium text-gray-900">
            Installation
          </label>
          <select
            id={ids.inst}
            className={inputClass}
            value={params.installation_id ?? ""}
            onChange={(e) => setParam("installation_id", e.target.value)}
          >
            <option value="">All installations</option>
            {installations.data?.items.map((i) => (
              <option key={i.id} value={i.id}>
                {i.agent.name}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor={ids.state} className="mb-1 block text-sm font-medium text-gray-900">
            State
          </label>
          <select
            id={ids.state}
            className={inputClass}
            value={params.state ?? ""}
            onChange={(e) => setParam("state", e.target.value)}
          >
            <option value="">Any state</option>
            {RUN_STATES.map((s) => (
              <option key={s} value={s}>
                {humanize(s)}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor={ids.trigger} className="mb-1 block text-sm font-medium text-gray-900">
            Trigger
          </label>
          <select
            id={ids.trigger}
            className={inputClass}
            value={params.trigger ?? ""}
            onChange={(e) => setParam("trigger", e.target.value)}
          >
            <option value="">Any trigger</option>
            {TRIGGERS.map((t) => (
              <option key={t} value={t}>
                {humanize(t)}
              </option>
            ))}
          </select>
        </div>
      </div>
      <ErrorBanner error={runs.error} />
      {runs.isPending ? <Spinner /> : <RunsTable runs={items} />}
      {runs.hasNextPage && (
        <div className="mt-4 text-center">
          <Button onClick={() => void runs.fetchNextPage()} disabled={runs.isFetchingNextPage}>
            {runs.isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        </div>
      )}
    </>
  );
}
