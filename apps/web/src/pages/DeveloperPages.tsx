import { useEffect, useRef } from "react";
import { Link, useParams } from "react-router";

import type { DeveloperAgent } from "../api/types";
import { BuildStateBadge } from "../components/BuildStateBadge";
import { CertificationReport } from "../components/CertificationReport";
import { ErrorBanner } from "../components/ErrorBanner";
import { CertStateBadge } from "../components/TrustPanel";
import { Badge, Card, EmptyState, PageHeader, Spinner } from "../components/ui";
import {
  isBuilding,
  useBuildLog,
  useDevAgent,
  useDevAgents,
  useDevVersion,
  useSetListing,
} from "../features/developer/hooks";
import { formatDateTime } from "../lib/format";

export const QUICK_START = [
  "agentmkt init my-agent --template helpdesk",
  "cd my-agent",
  "agentmkt validate",
  "agentmkt test --scenario all",
  "agentmkt login",
  "agentmkt publish",
];

function ListedToggle({ agent }: { agent: DeveloperAgent }) {
  const setListing = useSetListing(agent.slug);
  return (
    <div>
      <label className="inline-flex cursor-pointer items-center gap-2 text-sm">
        <input
          type="checkbox"
          role="switch"
          checked={agent.listed}
          disabled={setListing.isPending}
          onChange={(e) => setListing.mutate(e.target.checked)}
          aria-label={`Listed in the marketplace: ${agent.name}`}
          className="peer sr-only"
        />
        <span
          aria-hidden="true"
          className="relative h-5 w-9 rounded-full bg-gray-400 transition-colors peer-checked:bg-green-700 peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-blue-700 after:absolute after:top-0.5 after:left-0.5 after:size-4 after:rounded-full after:bg-white after:transition-transform peer-checked:after:translate-x-4"
        />
        <span>{agent.listed ? "Listed" : "Unlisted"}</span>
      </label>
      <ErrorBanner error={setListing.error} />
    </div>
  );
}

/** `/developer`: my agents (slug, name, latest version, build state, listed) and a quick start. */
export function DeveloperHomePage() {
  const agents = useDevAgents();
  return (
    <>
      <PageHeader title="My agents" subtitle="Agents you have published with the CLI." />
      <ErrorBanner error={agents.error} />
      {agents.isPending ? (
        <Spinner />
      ) : agents.data && agents.data.items.length === 0 ? (
        <EmptyState>You have not published an agent yet. Use the quick start below.</EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-gray-200 bg-white">
          <table className="w-full text-left text-sm">
            <caption className="sr-only">My agents</caption>
            <thead className="bg-blue-50 text-xs font-semibold text-blue-950">
              <tr>
                <th scope="col" className="px-3 py-2">
                  Slug
                </th>
                <th scope="col" className="px-3 py-2">
                  Name
                </th>
                <th scope="col" className="px-3 py-2">
                  Latest version
                </th>
                <th scope="col" className="px-3 py-2">
                  Build
                </th>
                <th scope="col" className="px-3 py-2">
                  Certification
                </th>
                <th scope="col" className="px-3 py-2">
                  Listed
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {agents.data?.items.map((agent) => {
                // `versions` is newest first; the newest upload shows the current build.
                const newest = agent.versions[0];
                return (
                  <tr key={agent.id}>
                    <td className="px-3 py-2 font-mono">
                      <Link
                        to={`/developer/agents/${agent.slug}`}
                        className="text-blue-800 underline"
                      >
                        {agent.slug}
                      </Link>
                    </td>
                    <td className="px-3 py-2">{agent.name}</td>
                    <td className="px-3 py-2">
                      {agent.latest_version ? (
                        <Link
                          to={`/developer/versions/${agent.latest_version.id}`}
                          className="text-blue-800 underline"
                        >
                          v{agent.latest_version.version}
                        </Link>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="px-3 py-2">
                      {newest ? (
                        <span className="inline-flex items-center gap-2">
                          <BuildStateBadge state={newest.build_state} />
                          <span className="text-xs text-gray-700">v{newest.version}</span>
                        </span>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="px-3 py-2">
                      {newest ? <CertStateBadge state={newest.cert_state} /> : "—"}
                    </td>
                    <td className="px-3 py-2">
                      <ListedToggle agent={agent} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <Card aria-labelledby="quickstart-heading" className="mt-6">
        <h2 id="quickstart-heading" className="mb-2 text-lg font-semibold">
          Quick start
        </h2>
        <p className="mb-3 text-sm text-gray-800">
          Create, test and publish an agent from your terminal with the <code>agentmkt</code> CLI.
          Publishing builds the image here; this page and the version page show the build log.
        </p>
        <pre className="overflow-x-auto rounded-md bg-gray-900 p-3 font-mono text-sm text-gray-100">
          {QUICK_START.map((c) => `$ ${c}`).join("\n")}
        </pre>
        <p className="mt-2 text-sm text-gray-800">
          For CI, create an{" "}
          <Link to="/developer/tokens" className="text-blue-800 underline">
            API token
          </Link>
          .
        </p>
      </Card>
    </>
  );
}

/** `/developer/agents/:slug`: versions table with build and certification states (analytics and ratings are Phase 3). */
export function DeveloperAgentPage() {
  const { slug } = useParams();
  const agent = useDevAgent(slug);
  if (agent.isPending) return <Spinner />;
  if (agent.isError) return <ErrorBanner error={agent.error} title="Could not load this agent" />;
  const a = agent.data;
  return (
    <>
      <PageHeader
        title={a.name}
        subtitle={<span className="font-mono">{a.slug}</span>}
        actions={<ListedToggle agent={a} />}
      />
      <h2 className="mb-2 text-lg font-semibold">Versions</h2>
      {a.versions.length === 0 ? (
        <EmptyState>No versions yet.</EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-gray-200 bg-white">
          <table className="w-full text-left text-sm">
            <caption className="sr-only">Versions of {a.name}</caption>
            <thead className="bg-blue-50 text-xs font-semibold text-blue-950">
              <tr>
                <th scope="col" className="px-3 py-2">
                  Version
                </th>
                <th scope="col" className="px-3 py-2">
                  Build
                </th>
                <th scope="col" className="px-3 py-2">
                  Certification
                </th>
                <th scope="col" className="px-3 py-2">
                  Uploaded
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {a.versions.map((v) => (
                <tr key={v.id}>
                  <td className="px-3 py-2">
                    <Link to={`/developer/versions/${v.id}`} className="text-blue-800 underline">
                      v{v.version}
                    </Link>
                    {a.latest_version?.id === v.id && (
                      <Badge tone="blue" className="ml-2">
                        Latest
                      </Badge>
                    )}
                  </td>
                  <td className="px-3 py-2">
                    <BuildStateBadge state={v.build_state} />
                  </td>
                  <td className="px-3 py-2">
                    <CertStateBadge state={v.cert_state} />
                  </td>
                  <td className="px-3 py-2">{formatDateTime(v.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function BuildLog({ versionId, building }: { versionId: string; building: boolean }) {
  const log = useBuildLog(versionId, building);
  const ref = useRef<HTMLPreElement>(null);
  const text = log.data ?? "";
  const wasBuilding = useRef(building);
  const { refetch } = log;

  // Fetch the complete log once more when the build finishes.
  useEffect(() => {
    if (wasBuilding.current && !building) void refetch();
    wasBuilding.current = building;
  }, [building, refetch]);

  // Auto-scroll to the newest line while the build is running.
  useEffect(() => {
    if (building && ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [text, building]);

  return (
    <>
      <ErrorBanner error={log.error} />
      <pre
        ref={ref}
        tabIndex={0}
        aria-label="Build log"
        aria-live={building ? "polite" : undefined}
        aria-busy={building}
        data-testid="build-log"
        className="max-h-[480px] overflow-auto rounded-md bg-gray-900 p-3 font-mono text-xs whitespace-pre-wrap text-gray-100"
      >
        {log.isPending ? "Loading…" : text || "(no output yet)"}
      </pre>
    </>
  );
}

/** `/developer/versions/:id`: build state, live build log, capabilities, certification report. */
export function DeveloperVersionPage() {
  const { id } = useParams();
  const version = useDevVersion(id);
  if (version.isPending) return <Spinner />;
  if (version.isError)
    return <ErrorBanner error={version.error} title="Could not load this version" />;
  const v = version.data;
  const building = isBuilding(v);
  return (
    <>
      <PageHeader
        title={`${v.agent_slug} v${v.version}`}
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            <BuildStateBadge state={v.build_state} />
            <CertStateBadge state={v.cert_state} />
            <span>Uploaded {formatDateTime(v.created_at)}</span>
            {v.published_at && <span>· Published {formatDateTime(v.published_at)}</span>}
          </span>
        }
        actions={
          <Link
            to={`/developer/agents/${v.agent_slug}`}
            className="text-sm text-blue-800 underline"
          >
            All versions
          </Link>
        }
      />
      {v.build_state === "failed" && v.build_error && (
        <div
          role="alert"
          className="mb-4 rounded-md border border-red-300 bg-red-50 p-3 text-sm text-red-900"
        >
          <p className="font-semibold">Build failed</p>
          <p className="font-mono whitespace-pre-wrap">{v.build_error}</p>
        </div>
      )}
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_280px]">
        <div className="min-w-0 space-y-6">
          <Card aria-labelledby="cert-heading">
            <h2 id="cert-heading" className="mb-3 flex items-center gap-2 text-lg font-semibold">
              Certification
              {(v.cert_state === "pending" || v.cert_state === "running") && (
                <span className="text-sm font-normal text-gray-700">(updating)</span>
              )}
            </h2>
            {v.certification ? (
              <CertificationReport report={v.certification} />
            ) : (
              <p className="text-sm text-gray-800">
                {v.cert_state === "not_required"
                  ? "Internal versions skip certification."
                  : v.cert_state === "pending"
                    ? "Certification starts after the build succeeds."
                    : "No certification report yet."}
              </p>
            )}
          </Card>
          <Card aria-labelledby="log-heading">
            <h2 id="log-heading" className="mb-2 flex items-center gap-2 text-lg font-semibold">
              Build log{" "}
              {building && <span className="text-sm font-normal text-gray-700">(updating)</span>}
            </h2>
            <BuildLog versionId={v.id} building={building} />
          </Card>
        </div>
        <div className="space-y-6">
          <Card aria-labelledby="caps-heading">
            <h2 id="caps-heading" className="mb-2 text-lg font-semibold">
              Capabilities
            </h2>
            {v.capabilities.length === 0 ? (
              <p className="text-sm text-gray-800">None</p>
            ) : (
              <ul className="space-y-1 font-mono text-sm">
                {v.capabilities.map((c) => (
                  <li key={c}>{c}</li>
                ))}
              </ul>
            )}
          </Card>
          {v.image_digest && (
            <Card aria-labelledby="image-heading">
              <h2 id="image-heading" className="mb-2 text-lg font-semibold">
                Image
              </h2>
              <p className="font-mono text-xs break-all">{v.image_digest}</p>
            </Card>
          )}
        </div>
      </div>
    </>
  );
}
