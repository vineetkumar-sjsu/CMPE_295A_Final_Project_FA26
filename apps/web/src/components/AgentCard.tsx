import { Link } from "react-router";

import type { AgentSummary, TrustSummary } from "../api/types";
import { formatMicros, formatPricing, humanize, modeLabel } from "../lib/format";
import { Badge, type Tone } from "./ui";

/** Trust badge: P1 "Unverified"; from P2 "Reliability 92%" (green ≥ 0.9, amber ≥ 0.75). */
export function trustBadge(trust: TrustSummary | null | undefined): { label: string; tone: Tone } {
  if (!trust || trust.pass_k === null) return { label: "Unverified", tone: "gray" };
  const pct = Math.round(trust.pass_k * 100);
  const tone: Tone = trust.pass_k >= 0.9 ? "green" : trust.pass_k >= 0.75 ? "amber" : "red";
  return { label: `Reliability ${pct}%`, tone };
}

export function AgentCard({ agent }: { agent: AgentSummary }) {
  const trust = trustBadge(agent.trust);
  const modes = agent.latest_version?.modes ?? [];
  return (
    <Link
      to={`/marketplace/${agent.slug}`}
      className="flex h-full flex-col rounded-lg border border-gray-200 bg-white p-4 shadow-sm transition-shadow hover:border-gray-300 hover:shadow-md"
    >
      <div className="flex items-start justify-between gap-2">
        <h2 className="text-base font-semibold text-gray-950">{agent.name}</h2>
        {agent.installed && <Badge tone="blue">Installed</Badge>}
      </div>
      <p className="mt-0.5 text-xs text-gray-700">by {agent.publisher_name}</p>
      <p className="mt-2 line-clamp-2 text-sm text-gray-800">{agent.summary}</p>
      <div className="mt-3 flex flex-wrap gap-1.5">
        <Badge tone="purple">{humanize(agent.category)}</Badge>
        {modes.map((m) => (
          <Badge key={m}>{modeLabel(m)}</Badge>
        ))}
      </div>
      <div className="mt-auto flex flex-wrap items-center justify-between gap-2 pt-4 text-sm">
        <span className="font-medium text-gray-900">
          {formatPricing(agent.latest_version?.pricing)}
        </span>
        <span className="flex items-center gap-1.5">
          {agent.trust?.cert_state === "passed" && <Badge tone="green">✓ Certified</Badge>}
          <Badge tone={trust.tone}>{trust.label}</Badge>
        </span>
      </div>
      {agent.trust?.avg_cost_micros != null && (
        <p className="mt-1 text-xs text-gray-700">
          ~{formatMicros(agent.trust.avg_cost_micros)} per run
        </p>
      )}
    </Link>
  );
}
