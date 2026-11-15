import { useParams } from "react-router";

import { trustBadge } from "../components/AgentCard";
import { ErrorBanner } from "../components/ErrorBanner";
import { Markdown } from "../components/Markdown";
import { PermissionList } from "../components/PermissionList";
import { TrustPanel } from "../components/TrustPanel";
import { Badge, Card, LinkButton, PageHeader, Spinner } from "../components/ui";
import { useAgent } from "../features/catalog/hooks";
import { useInstallations } from "../features/installations/hooks";
import { formatDateTime, formatDuration, formatPricing, humanize, modeLabel } from "../lib/format";
import { floorToolsIn, policyRuleTexts, toolNamesFromCapabilities } from "../lib/policy";

export const MODE_EXPLANATIONS: Record<string, string> = {
  ready_to_use: "Works immediately with a demo sandbox business and recommended settings.",
  configurable: "Use your own Stripe test account and your own settings.",
};

export function AgentDetailPage() {
  const { slug } = useParams();
  const agent = useAgent(slug);
  const installations = useInstallations();

  if (agent.isPending) return <Spinner />;
  if (agent.isError) return <ErrorBanner error={agent.error} title="Could not load this agent" />;
  const a = agent.data;
  const installation = installations.data?.items.find((i) => i.agent.slug === a.slug);
  const trust = trustBadge(a.trust);
  const certified = a.trust?.cert_state === "passed" || a.trust?.cert_state === "failed";
  const reportHref =
    a.latest_version && certified
      ? `/marketplace/${a.slug}/versions/${encodeURIComponent(a.latest_version.version)}/certification`
      : null;
  const floorTools = floorToolsIn(
    toolNamesFromCapabilities(a.manifest.permissions.map((p) => p.capability)),
  );
  const defaultRules = a.manifest.default_policy
    ? policyRuleTexts(
        { ...a.manifest.default_policy, timezone: a.manifest.default_policy.timezone || "UTC" },
        floorTools,
      )
    : floorTools.map((t) => `Always ask me before ${t} (platform rule)`);

  const action =
    a.installed || installation ? (
      <LinkButton
        variant="secondary"
        to={installation ? `/installations/${installation.id}` : "/installations"}
      >
        Installed — open
      </LinkButton>
    ) : a.latest_version ? (
      <LinkButton variant="primary" to={`/marketplace/${a.slug}/install`}>
        Install
      </LinkButton>
    ) : null;

  return (
    <>
      <PageHeader
        title={a.name}
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            <span>by {a.publisher_name}</span>
            {a.latest_version && <span>· v{a.latest_version.version}</span>}
            <Badge tone="purple">{humanize(a.category)}</Badge>
            {a.trust?.cert_state === "passed" && <Badge tone="green">✓ Certified</Badge>}
            <Badge tone={trust.tone}>{trust.label}</Badge>
            <span>· {formatPricing(a.latest_version?.pricing ?? a.manifest.pricing)}</span>
          </span>
        }
        actions={action}
      />
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_360px]">
        <div className="space-y-6">
          <Card aria-labelledby="about-heading">
            <h2 id="about-heading" className="mb-2 text-lg font-semibold">
              About
            </h2>
            <p className="mb-3 text-sm text-gray-800">{a.summary}</p>
            <Markdown>{a.description}</Markdown>
          </Card>
          <Card aria-labelledby="versions-heading">
            <h2 id="versions-heading" className="mb-2 text-lg font-semibold">
              Versions
            </h2>
            <ul className="divide-y divide-gray-100 text-sm">
              {a.versions.map((v) => (
                <li key={v.id} className="flex flex-wrap justify-between gap-2 py-2">
                  <span className="font-medium">v{v.version}</span>
                  <span className="text-gray-700">
                    {v.published_at ? `Published ${formatDateTime(v.published_at)}` : "Unpublished"}
                  </span>
                </li>
              ))}
            </ul>
          </Card>
        </div>
        <div className="space-y-6">
          <Card aria-labelledby="perm-heading">
            <h2 id="perm-heading" className="mb-3 text-lg font-semibold">
              Permissions
            </h2>
            <PermissionList permissions={a.manifest.permissions} />
          </Card>
          <Card aria-labelledby="trust-heading">
            <h2 id="trust-heading" className="mb-2 text-lg font-semibold">
              Trust
            </h2>
            <TrustPanel trust={a.trust} reportHref={reportHref} />
          </Card>
          <Card aria-labelledby="modes-heading">
            <h2 id="modes-heading" className="mb-2 text-lg font-semibold">
              Delivery modes
            </h2>
            <dl className="space-y-2 text-sm">
              {a.manifest.modes.map((m) => (
                <div key={m}>
                  <dt className="font-medium text-gray-950">{modeLabel(m)}</dt>
                  <dd className="text-gray-800">{MODE_EXPLANATIONS[m]}</dd>
                </div>
              ))}
            </dl>
          </Card>
          <Card aria-labelledby="res-heading">
            <h2 id="res-heading" className="mb-2 text-lg font-semibold">
              Resources
            </h2>
            <p className="text-sm text-gray-800">
              Maximum run time: {formatDuration(a.manifest.resources.active_timeout_s)}
            </p>
          </Card>
          <Card aria-labelledby="policy-heading">
            <h2 id="policy-heading" className="mb-2 text-lg font-semibold">
              Default policy
            </h2>
            {defaultRules.length === 0 ? (
              <p className="text-sm text-gray-800">No default limits or approvals.</p>
            ) : (
              <ul className="list-disc space-y-1 pl-5 text-sm text-gray-800">
                {defaultRules.map((line, i) => (
                  <li key={i}>{line}</li>
                ))}
              </ul>
            )}
            <p className="mt-2 text-xs text-gray-700">You can change it when you install.</p>
          </Card>
        </div>
      </div>
    </>
  );
}
