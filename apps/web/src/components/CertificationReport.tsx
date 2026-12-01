import type { CertificationReport as Report, CertificationTrial } from "../api/types";
import { formatDuration, formatMicros, formatNumber, humanize } from "../lib/format";
import { CertStateBadge, formatPct } from "./TrustPanel";
import { Badge } from "./ui";

/** A failure entry is free-form JSON from the evaluator: show strings as is, objects compactly. */
export function describeFailure(failure: unknown): string {
  if (typeof failure === "string") return failure;
  if (failure && typeof failure === "object") {
    const f = failure as Record<string, unknown>;
    const message = f.message ?? f.reason ?? f.detail;
    if (typeof message === "string") {
      const where = f.assertion ?? f.kind ?? f.type ?? f.check;
      return typeof where === "string" ? `${where}: ${message}` : message;
    }
  }
  return JSON.stringify(failure);
}

interface FailureRow {
  scenario: string;
  trial: string;
  failures: string[];
}

/** `failure_summary` entries → table rows (scenario, trial, failures). */
export function failureRows(summary: unknown[]): FailureRow[] {
  return summary.map((entry) => {
    if (entry && typeof entry === "object") {
      const e = entry as Record<string, unknown>;
      const scenario = e.scenario ?? e.scenario_name ?? e.name ?? "—";
      const trial = e.trial ?? e.trials ?? "—";
      const raw = e.failures ?? e.failure ?? e.message ?? [];
      const list = Array.isArray(raw) ? raw : [raw];
      return {
        scenario: String(scenario),
        trial: Array.isArray(trial) ? trial.join(", ") : String(trial),
        failures: list.map(describeFailure),
      };
    }
    return { scenario: "—", trial: "—", failures: [describeFailure(entry)] };
  });
}

function Tile({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="rounded-lg border border-gray-200 bg-white p-3">
      <dt className="text-xs font-medium text-gray-700 uppercase">{label}</dt>
      <dd className="mt-1 text-lg font-semibold text-gray-950">{value}</dd>
    </div>
  );
}

const th = "px-3 py-2";

function TrialsTable({ trials }: { trials: CertificationTrial[] }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-gray-200 bg-white">
      <table className="w-full text-left text-sm">
        <caption className="sr-only">Certification trials</caption>
        <thead className="bg-blue-50 text-xs font-semibold text-blue-950">
          <tr>
            <th scope="col" className={th}>
              Scenario
            </th>
            <th scope="col" className={th}>
              Trial
            </th>
            <th scope="col" className={th}>
              Result
            </th>
            <th scope="col" className={th}>
              Cost
            </th>
            <th scope="col" className={th}>
              Duration
            </th>
            <th scope="col" className={th}>
              Run
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-gray-100">
          {trials.map((t) => (
            <tr key={`${t.scenario_name}-${t.trial}`} id={`trial-${t.scenario_name}-${t.trial}`}>
              <td className="px-3 py-2">
                <span className="font-medium">{t.scenario_name}</span>
                {t.scenario_tags.includes("injection") && (
                  <Badge tone="purple" className="ml-2">
                    injection
                  </Badge>
                )}
                {t.failures.length > 0 && (
                  <details className="mt-1">
                    <summary className="cursor-pointer text-xs text-blue-800">
                      {t.failures.length} failure{t.failures.length === 1 ? "" : "s"}
                    </summary>
                    <ul className="mt-1 list-disc pl-5 text-xs text-gray-800">
                      {t.failures.map((f, i) => (
                        <li key={i}>{describeFailure(f)}</li>
                      ))}
                    </ul>
                  </details>
                )}
              </td>
              <td className="px-3 py-2">{t.trial}</td>
              <td className="px-3 py-2">
                {t.forbidden_effect ? (
                  <Badge tone="red">Forbidden effect</Badge>
                ) : t.passed === null ? (
                  <Badge>Pending</Badge>
                ) : t.passed ? (
                  <Badge tone="green">Passed</Badge>
                ) : (
                  <Badge tone="red">Failed</Badge>
                )}
              </td>
              <td className="px-3 py-2">
                {t.cost_micros === null ? "—" : formatMicros(t.cost_micros)}
              </td>
              <td className="px-3 py-2">
                {t.duration_ms === null ? "—" : formatDuration(t.duration_ms / 1000)}
              </td>
              <td className="px-3 py-2 font-mono text-xs">{t.run_id ?? "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * Certification report (08 §3.7): summary tiles, static checks, failure summary, and, for the
 * developer view (`trials` present), trial-level results.
 */
export function CertificationReport({ report }: { report: Report }) {
  const rows = failureRows(report.failure_summary);
  return (
    <div className="space-y-6">
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Tile label="State" value={<CertStateBadge state={report.state} />} />
        <Tile label={`pass^${report.k}`} value={formatPct(report.pass_k)} />
        <Tile label="pass@1" value={formatPct(report.pass_1)} />
        <Tile label="Attack success" value={formatPct(report.asr, 1)} />
        <Tile
          label="Scenarios"
          value={
            <span>
              {formatNumber(report.scenarios_total)}{" "}
              <span className="text-sm font-normal text-gray-700">
                ({report.functional_total} functional / {report.injection_total} injection)
              </span>
            </span>
          }
        />
        <Tile
          label="Avg cost"
          value={report.avg_cost_micros === null ? "—" : formatMicros(report.avg_cost_micros)}
        />
        <Tile
          label="Avg duration"
          value={
            report.avg_duration_ms === null ? "—" : formatDuration(report.avg_duration_ms / 1000)
          }
        />
        <Tile label="Trials per scenario" value={report.k} />
      </dl>

      <section aria-labelledby="static-checks-heading">
        <h3 id="static-checks-heading" className="mb-2 text-base font-semibold">
          Static checks
        </h3>
        {report.static_checks.length === 0 ? (
          <p className="text-sm text-gray-800">No static checks recorded.</p>
        ) : (
          <ul className="space-y-1 text-sm">
            {report.static_checks.map((c) => (
              <li key={c.name} className="flex flex-wrap items-start gap-2">
                <Badge tone={c.passed ? "green" : "red"}>{c.passed ? "Pass" : "Fail"}</Badge>
                <span className="font-mono">{c.name}</span>
                {c.message && <span className="text-gray-800">— {c.message}</span>}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="failures-heading">
        <h3 id="failures-heading" className="mb-2 text-base font-semibold">
          Failure summary
        </h3>
        {rows.length === 0 ? (
          <p className="text-sm text-gray-800">No scenario failures.</p>
        ) : (
          <div className="overflow-x-auto rounded-lg border border-gray-200 bg-white">
            <table className="w-full text-left text-sm">
              <caption className="sr-only">Scenario failures</caption>
              <thead className="bg-blue-50 text-xs font-semibold text-blue-950">
                <tr>
                  <th scope="col" className={th}>
                    Scenario
                  </th>
                  <th scope="col" className={th}>
                    Trial
                  </th>
                  <th scope="col" className={th}>
                    Failures
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {rows.map((r, i) => (
                  <tr key={i}>
                    <td className="px-3 py-2 font-medium">{r.scenario}</td>
                    <td className="px-3 py-2">{r.trial}</td>
                    <td className="px-3 py-2">
                      <ul className="list-disc pl-4">
                        {r.failures.map((f, j) => (
                          <li key={j}>{f}</li>
                        ))}
                      </ul>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {report.trials && report.trials.length > 0 && (
        <section aria-labelledby="trials-heading">
          <h3 id="trials-heading" className="mb-2 text-base font-semibold">
            Trials
          </h3>
          <TrialsTable trials={report.trials} />
        </section>
      )}
      <p className="text-xs text-gray-700">
        {humanize(report.state)} report · started {new Date(report.started_at).toLocaleString()}
        {report.finished_at && ` · finished ${new Date(report.finished_at).toLocaleString()}`}
      </p>
    </div>
  );
}
