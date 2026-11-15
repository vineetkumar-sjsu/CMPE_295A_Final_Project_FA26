import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import type { Installation } from "../api/types";
import { ErrorBanner } from "../components/ErrorBanner";
import { Modal } from "../components/Modal";
import { RunNowButton } from "../components/RunNowButton";
import { RunsTable } from "../components/RunsTable";
import { SchemaForm } from "../components/SchemaForm";
import { Tabs } from "../components/Tabs";
import { useToast } from "../components/Toast";
import { Badge, Button, Card, PageHeader, Spinner } from "../components/ui";
import { useAgent } from "../features/catalog/hooks";
import {
  installationStatus,
  useDeleteInstallation,
  useInstallation,
  usePatchInstallation,
} from "../features/installations/hooks";
import { useRuns } from "../features/runs/hooks";
import { formatDateTime, modeLabel } from "../lib/format";
import {
  KnowledgeTab,
  PauseButton,
  PolicyTab,
  SchedulesTab,
  SpendTodayCard,
  VersionCard,
  WebhooksTab,
} from "./InstallationTabs";

const TABS = [
  { id: "overview", label: "Overview" },
  { id: "runs", label: "Runs" },
  { id: "settings", label: "Settings" },
  { id: "policy", label: "Policy" },
  { id: "schedules", label: "Schedules" },
  { id: "webhooks", label: "Webhooks" },
  { id: "knowledge", label: "Knowledge" },
];

function OverviewTab({ inst }: { inst: Installation }) {
  const recent = useRuns({ installation_id: inst.id, limit: 5 });
  const runs = recent.data?.pages[0]?.items ?? [];
  return (
    <div className="space-y-6">
      <Card>
        <div className="flex flex-wrap items-center gap-3">
          <RunNowButton installation={inst} />
          <PauseButton inst={inst} />
          <a
            href={inst.sandbox_url}
            target="_blank"
            rel="noreferrer"
            className="text-sm font-medium text-blue-800 underline"
          >
            Open sandbox<span className="sr-only"> (opens in a new tab)</span>
          </a>
        </div>
        {!inst.enabled && (
          <p className="mt-3 text-sm text-gray-800">
            Paused: runs cannot start and the agent cannot take actions until you resume.
          </p>
        )}
        {inst.enabled && !inst.readiness.ready && inst.readiness.missing.length > 0 && (
          <p className="mt-3 text-sm text-amber-900">
            Not ready: missing {inst.readiness.missing.join(", ")}.
            {inst.readiness.missing.some((m) => m.startsWith("connection:")) && (
              <>
                {" "}
                <Link to="/connections" className="underline">
                  Add a connection
                </Link>
              </>
            )}
          </p>
        )}
      </Card>
      <SpendTodayCard inst={inst} />
      <section aria-labelledby="recent-runs">
        <h2 id="recent-runs" className="mb-2 text-lg font-semibold">
          Recent runs
        </h2>
        <ErrorBanner error={recent.error} />
        {recent.isPending ? (
          <Spinner />
        ) : (
          <RunsTable runs={runs} showAgent={false} caption="Recent runs" />
        )}
      </section>
    </div>
  );
}

function RunsTab({ inst }: { inst: Installation }) {
  const runs = useRuns({ installation_id: inst.id });
  const items = runs.data?.pages.flatMap((p) => p.items) ?? [];
  return (
    <>
      <ErrorBanner error={runs.error} />
      {runs.isPending ? (
        <Spinner />
      ) : (
        <RunsTable runs={items} showAgent={false} caption="Runs of this installation" />
      )}
      {runs.hasNextPage && (
        <div className="mt-4 text-center">
          <Button onClick={() => void runs.fetchNextPage()} disabled={runs.isFetchingNextPage}>
            Load more
          </Button>
        </div>
      )}
    </>
  );
}

function ConfigForm({ inst }: { inst: Installation }) {
  const agent = useAgent(inst.agent.slug);
  const patch = usePatchInstallation(inst.id);
  const toast = useToast();
  if (agent.isPending) return <Spinner />;
  if (agent.isError) return <ErrorBanner error={agent.error} title="Could not load the settings" />;
  return (
    <>
      <ErrorBanner error={patch.error} />
      <SchemaForm
        schema={agent.data.manifest.configuration_schema}
        formData={inst.config}
        serverError={patch.error}
        serverErrorPrefix="config"
        idPrefix="config"
        onSubmit={(config) =>
          patch.mutate({ config }, { onSuccess: () => toast("Settings saved") })
        }
      >
        <Button type="submit" variant="primary" disabled={patch.isPending}>
          {patch.isPending ? "Saving…" : "Save settings"}
        </Button>
      </SchemaForm>
    </>
  );
}

function SettingsTab({ inst }: { inst: Installation }) {
  const [confirming, setConfirming] = useState(false);
  const remove = useDeleteInstallation(inst);
  const navigate = useNavigate();
  const toast = useToast();
  return (
    <div className="space-y-6">
      <Card aria-labelledby="mode-heading">
        <h2 id="mode-heading" className="mb-1 text-lg font-semibold">
          Mode
        </h2>
        <p className="text-sm">{modeLabel(inst.mode)}</p>
        <p className="mt-1 text-sm text-gray-700">To change mode, uninstall and install again.</p>
      </Card>
      <VersionCard inst={inst} />
      {inst.mode === "configurable" && (
        <Card aria-labelledby="config-heading">
          <h2 id="config-heading" className="mb-3 text-lg font-semibold">
            Settings
          </h2>
          <ConfigForm inst={inst} />
        </Card>
      )}
      <Card aria-labelledby="danger-heading" className="border-red-200">
        <h2 id="danger-heading" className="mb-1 text-lg font-semibold text-red-900">
          Uninstall
        </h2>
        <p className="mb-3 text-sm text-gray-800">
          Cancels active runs and deletes the sandbox workspace, schedules and webhooks.
        </p>
        <Button variant="danger" onClick={() => setConfirming(true)}>
          Uninstall
        </Button>
      </Card>
      {confirming && (
        <Modal title={`Uninstall ${inst.agent.name}?`} onClose={() => setConfirming(false)}>
          <p className="text-sm text-gray-800">
            Active runs are cancelled and the sandbox workspace is deleted. This cannot be undone.
          </p>
          <ErrorBanner error={remove.error} />
          <div className="mt-4 flex justify-end gap-2">
            <Button onClick={() => setConfirming(false)}>Keep it</Button>
            <Button
              variant="danger"
              disabled={remove.isPending}
              onClick={() =>
                remove.mutate(undefined, {
                  onSuccess: () => {
                    toast("Uninstalled");
                    navigate("/installations");
                  },
                })
              }
            >
              {remove.isPending ? "Uninstalling…" : "Uninstall"}
            </Button>
          </div>
        </Modal>
      )}
    </div>
  );
}

export function InstallationPage() {
  const { id } = useParams();
  const [search, setSearch] = useSearchParams();
  const installation = useInstallation(id);
  const tab = TABS.some((t) => t.id === search.get("tab")) ? search.get("tab")! : "overview";

  if (installation.isPending) return <Spinner />;
  if (installation.isError)
    return <ErrorBanner error={installation.error} title="Could not load this installation" />;
  const inst = installation.data;
  const status = installationStatus(inst);

  return (
    <>
      <PageHeader
        title={inst.agent.name}
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            <span>v{inst.version.version}</span>
            <Badge>{modeLabel(inst.mode)}</Badge>
            <Badge tone={status.tone}>{status.label}</Badge>
            <span>· Installed {formatDateTime(inst.created_at)}</span>
          </span>
        }
      />
      <Tabs
        label="Installation sections"
        tabs={TABS}
        value={tab}
        onChange={(t) => setSearch(t === "overview" ? {} : { tab: t }, { replace: true })}
      >
        {tab === "overview" && <OverviewTab inst={inst} />}
        {tab === "runs" && <RunsTab inst={inst} />}
        {tab === "settings" && <SettingsTab inst={inst} />}
        {tab === "policy" && <PolicyTab inst={inst} />}
        {tab === "schedules" && <SchedulesTab inst={inst} />}
        {tab === "webhooks" && <WebhooksTab inst={inst} />}
        {tab === "knowledge" && <KnowledgeTab inst={inst} />}
      </Tabs>
    </>
  );
}
