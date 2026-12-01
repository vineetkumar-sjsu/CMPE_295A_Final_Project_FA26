import { Link } from "react-router";

import type { RunSummary } from "../api/types";
import {
  formatDateTime,
  formatDuration,
  formatMicros,
  humanize,
  secondsBetween,
} from "../lib/format";
import { RunStateBadge } from "./RunStateBadge";
import { EmptyState } from "./ui";

/** Run list table (used by /runs, the installation Runs tab and Overview's recent runs). */
export function RunsTable({
  runs,
  showAgent = true,
  caption = "Runs",
}: {
  runs: RunSummary[];
  showAgent?: boolean;
  caption?: string;
}) {
  if (runs.length === 0) return <EmptyState>No runs yet.</EmptyState>;
  return (
    <div className="overflow-x-auto rounded-lg border border-gray-200 bg-white">
      <table className="w-full text-left text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead className="bg-blue-50 text-xs font-semibold text-blue-950">
          <tr>
            <th scope="col" className="px-3 py-2">
              Run
            </th>
            {showAgent && (
              <th scope="col" className="px-3 py-2">
                Agent
              </th>
            )}
            <th scope="col" className="px-3 py-2">
              State
            </th>
            <th scope="col" className="px-3 py-2">
              Trigger
            </th>
            <th scope="col" className="px-3 py-2">
              Created
            </th>
            <th scope="col" className="px-3 py-2">
              Duration
            </th>
            <th scope="col" className="px-3 py-2 text-right">
              Cost
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-gray-100">
          {runs.map((run) => (
            <tr key={run.id}>
              <td className="px-3 py-2">
                <Link to={`/runs/${run.id}`} className="font-mono text-blue-800 underline">
                  {run.id.slice(0, 8)}
                </Link>
              </td>
              {showAgent && (
                <td className="px-3 py-2">
                  {run.agent.name}{" "}
                  <span className="text-xs text-gray-700">v{run.agent.version}</span>
                </td>
              )}
              <td className="px-3 py-2">
                <RunStateBadge state={run.state} />
              </td>
              <td className="px-3 py-2">{humanize(run.trigger)}</td>
              <td className="px-3 py-2 whitespace-nowrap">{formatDateTime(run.created_at)}</td>
              <td className="px-3 py-2">
                {run.started_at
                  ? formatDuration(secondsBetween(run.started_at, run.finished_at))
                  : "—"}
              </td>
              <td className="px-3 py-2 text-right font-mono">{formatMicros(run.cost_micros)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
