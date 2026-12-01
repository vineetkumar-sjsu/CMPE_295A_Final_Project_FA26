import { Link } from "react-router";

import type { Installation } from "../api/types";
import { ErrorBanner } from "../components/ErrorBanner";
import { RunNowButton } from "../components/RunNowButton";
import { RunStateBadge } from "../components/RunStateBadge";
import { Badge, EmptyState, LinkButton, PageHeader, Spinner } from "../components/ui";
import { installationStatus, useInstallations } from "../features/installations/hooks";
import { useLatestRun } from "../features/runs/hooks";
import { modeLabel } from "../lib/format";

function LastRunCell({ installationId }: { installationId: string }) {
  const latest = useLatestRun(installationId);
  if (latest.isPending) return <span className="text-gray-700">…</span>;
  if (!latest.data) return <span className="text-gray-700">Never run</span>;
  return (
    <Link to={`/runs/${latest.data.id}`} aria-label={`Last run: ${latest.data.state}`}>
      <RunStateBadge state={latest.data.state} />
    </Link>
  );
}

function Row({ inst }: { inst: Installation }) {
  const status = installationStatus(inst);
  return (
    <tr>
      <td className="px-3 py-2 font-medium">
        <Link to={`/installations/${inst.id}`} className="text-blue-800 underline">
          {inst.agent.name}
        </Link>
      </td>
      <td className="px-3 py-2">v{inst.version.version}</td>
      <td className="px-3 py-2">{modeLabel(inst.mode)}</td>
      <td className="px-3 py-2">
        <Badge tone={status.tone}>{status.label}</Badge>
      </td>
      <td className="px-3 py-2">
        <LastRunCell installationId={inst.id} />
      </td>
      <td className="px-3 py-2">
        <div className="flex flex-wrap justify-end gap-2">
          <RunNowButton installation={inst} variant="secondary" />
          <LinkButton to={`/installations/${inst.id}`}>
            Open <span className="sr-only">{inst.agent.name}</span>
          </LinkButton>
        </div>
      </td>
    </tr>
  );
}

export function InstallationsPage() {
  const installations = useInstallations();
  return (
    <>
      <PageHeader title="Installations" subtitle="Agents installed for your business." />
      <ErrorBanner error={installations.error} />
      {installations.isPending ? (
        <Spinner />
      ) : installations.data && installations.data.items.length === 0 ? (
        <EmptyState>
          Nothing installed yet.{" "}
          <Link to="/marketplace" className="text-blue-800 underline">
            Browse the marketplace
          </Link>
          .
        </EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-gray-200 bg-white">
          <table className="w-full text-left text-sm">
            <caption className="sr-only">Installations</caption>
            <thead className="bg-blue-50 text-xs font-semibold text-blue-950">
              <tr>
                <th scope="col" className="px-3 py-2">
                  Agent
                </th>
                <th scope="col" className="px-3 py-2">
                  Version
                </th>
                <th scope="col" className="px-3 py-2">
                  Mode
                </th>
                <th scope="col" className="px-3 py-2">
                  Status
                </th>
                <th scope="col" className="px-3 py-2">
                  Last run
                </th>
                <th scope="col" className="px-3 py-2 text-right">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {installations.data?.items.map((inst) => (
                <Row key={inst.id} inst={inst} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
