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

/** Decorative stripe colour per category (visual only). */
const CATEGORY_STRIPES: Record<string, string> = {
  support: "border-t-green-500",
  finance: "border-t-amber-400",
  billing: "border-t-amber-400",
  accounting: "border-t-amber-400",
  sales: "border-t-purple-500",
  marketing: "border-t-purple-500",
};

export function AgentCard({ agent }: { agent: AgentSummary }) {
  const trust = trustBadge(agent.trust);
  const modes = agent.latest_version?.modes ?? [];
  return (
    <Link
      to={`/marketplace/${agent.slug}`}
      className={`flex h-full flex-col rounded-xl border border-t-4 border-gray-200 bg-white p-4 shadow-[0_1px_3px_rgb(30_27_75/0.07)] transition-shadow hover:border-x-blue-300 hover:border-b-blue-300 hover:shadow-lg hover:shadow-blue-950/10 ${CATEGORY_STRIPES[agent.category] ?? "border-t-blue-500"}`}
    >
      <div className="flex items-start justify-between gap-2">
        <h2 className="text-base font-bold text-gray-950">{agent.name}</h2>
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
        <span className="font-semibold text-blue-900">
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
