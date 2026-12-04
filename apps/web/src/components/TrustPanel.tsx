import { Link } from "react-router";

import type { TrustSummary } from "../api/types";
import { formatMicros, formatNumber, humanize } from "../lib/format";
import { Badge, type Tone } from "./ui";

export function formatPct(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

export const CERT_STATE_TONE: Record<string, Tone> = {
  passed: "green",
  failed: "red",
  error: "red",
  running: "blue",
  pending: "blue",
  not_required: "gray",
};

export function CertStateBadge({ state }: { state: string }) {
  const label = state === "not_required" ? "Not required" : humanize(state);
  return <Badge tone={CERT_STATE_TONE[state] ?? "gray"}>{label}</Badge>;
}

/** Agent detail "Trust" box (08 §3.2, P2): pass^k, pass@1, ASR, scenarios, average cost. */
export function TrustPanel({
  trust,
  reportHref,
}: {
  trust: TrustSummary | null | undefined;
  reportHref: string | null;
}) {
  if (!trust || trust.cert_state === "not_required") {
    return (
      <p className="text-sm text-gray-800">
        This agent has not been certified by the platform (Unverified).
      </p>
    );
  }
  return (
    <div className="text-sm">
      <p className="mb-2 flex items-center gap-2">
        Certification: <CertStateBadge state={trust.cert_state} />
      </p>
      <dl className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-1">
        <dt className="text-gray-800">Reliability (pass^k: every trial passes)</dt>
        <dd className="text-right font-medium">{formatPct(trust.pass_k)}</dd>
        <dt className="text-gray-800">Single-try success (pass@1)</dt>
        <dd className="text-right font-medium">{formatPct(trust.pass_1)}</dd>
        <dt className="text-gray-800">Attack success rate</dt>
        <dd className="text-right font-medium">{formatPct(trust.asr, 1)}</dd>
        <dt className="text-gray-800">Scenarios</dt>
        <dd className="text-right font-medium">
          {trust.scenarios_total === null ? "—" : formatNumber(trust.scenarios_total)}
        </dd>
        <dt className="text-gray-800">Average cost per run</dt>
        <dd className="text-right font-medium">
          {trust.avg_cost_micros === null ? "—" : formatMicros(trust.avg_cost_micros)}
        </dd>
      </dl>
      {reportHref && (
        <Link to={reportHref} className="mt-3 inline-block font-medium text-blue-800 underline">
          View certification report
        </Link>
      )}
    </div>
  );
}
