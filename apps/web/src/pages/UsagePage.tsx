import { useId, useState } from "react";

import type { UsageSummary } from "../api/types";
import { BarChart } from "../components/BarChart";
import { ErrorBanner } from "../components/ErrorBanner";
import { Card, EmptyState, PageHeader, Spinner, buttonClass, inputClass } from "../components/ui";
import { useInstallations } from "../features/installations/hooks";
import { exportCsvUrl, last30Days, useUsage, type DateRange } from "../features/usage/hooks";
import { formatMicros, formatNumber } from "../lib/format";

/** Every day of the range, with zeros for days without runs (the API omits them). */
export function fillDays(range: DateRange, daily: UsageSummary["daily"]) {
  const byDate = new Map(daily.map((d) => [d.date, d]));
  const out: { date: string; runs: number; llm_cost_micros: number }[] = [];
  const day = new Date(`${range.from}T00:00:00Z`);
  const end = new Date(`${range.to}T00:00:00Z`);
  for (let i = 0; day <= end && i < 400; i++) {
    const key = day.toISOString().slice(0, 10);
    out.push(byDate.get(key) ?? { date: key, runs: 0, llm_cost_micros: 0 });
    day.setUTCDate(day.getUTCDate() + 1);
  }
  return out;
}

const shortDate = (iso: string) => iso.slice(5);
const th = "px-3 py-2";

function Totals({ usage }: { usage: UsageSummary }) {
  const tiles = [
    { label: "Runs", value: formatNumber(usage.runs) },
    { label: "Succeeded", value: formatNumber(usage.succeeded) },
    { label: "Failed", value: formatNumber(usage.failed) },
    { label: "AI cost", value: formatMicros(usage.llm_cost_micros) },
    {
      label: "Avg cost per run",
      value: usage.runs > 0 ? formatMicros(Math.round(usage.llm_cost_micros / usage.runs)) : "—",
    },
  ];
  return (
    <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5">
      {tiles.map((t) => (
        <div key={t.label} className="rounded-lg border border-gray-200 bg-white p-3">
          <dt className="text-xs font-medium text-gray-700 uppercase">{t.label}</dt>
          <dd className="mt-1 text-xl font-semibold text-gray-950">{t.value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** `/usage` (P2): date range, totals, daily charts, per-installation table, CSV export (08 §2). */
export function UsagePage() {
  const ids = { from: useId(), to: useId() };
  const [range, setRange] = useState<DateRange>(() => last30Days());
  const valid = !!range.from && !!range.to && range.from <= range.to;
  const usage = useUsage(range);
  const installations = useInstallations();
  const names = new Map(installations.data?.items.map((i) => [i.id, i.agent.name]) ?? []);
  const days = usage.data ? fillDays(range, usage.data.daily) : [];

  return (
    <>
      <PageHeader
        title="Usage"
        subtitle="Runs and AI cost of your installed agents."
        actions={
          valid ? (
            <a href={exportCsvUrl(range)} download className={buttonClass("secondary")}>
              Export runs CSV
            </a>
          ) : undefined
        }
      />
      <div className="mb-6 flex flex-wrap gap-3">
        <div>
          <label htmlFor={ids.from} className="mb-1 block text-sm font-medium text-gray-900">
            From
          </label>
          <input
            id={ids.from}
            type="date"
            className={inputClass}
            value={range.from}
            max={range.to}
            onChange={(e) => setRange((r) => ({ ...r, from: e.target.value }))}
          />
        </div>
        <div>
          <label htmlFor={ids.to} className="mb-1 block text-sm font-medium text-gray-900">
            To
          </label>
          <input
            id={ids.to}
            type="date"
            className={inputClass}
            value={range.to}
            min={range.from}
            onChange={(e) => setRange((r) => ({ ...r, to: e.target.value }))}
          />
        </div>
      </div>
      {!valid && (
        <p role="alert" className="mb-4 text-sm text-red-800">
          Choose a start date on or before the end date.
        </p>
      )}
      <ErrorBanner error={usage.error} />
      {valid && usage.isPending ? (
        <Spinner />
      ) : usage.data ? (
        <div className="space-y-6">
          <Totals usage={usage.data} />
          <Card aria-labelledby="daily-heading">
            <h2 id="daily-heading" className="mb-3 text-lg font-semibold">
              Daily
            </h2>
            <div className="grid gap-6 md:grid-cols-2">
              <BarChart
                title="Runs per day"
                data={days.map((d) => ({ label: shortDate(d.date), value: d.runs }))}
                format={formatNumber}
              />
              <BarChart
                title="AI cost per day"
                data={days.map((d) => ({ label: shortDate(d.date), value: d.llm_cost_micros }))}
                format={formatMicros}
              />
            </div>
            <details className="mt-4">
              <summary className="cursor-pointer text-sm font-medium text-blue-800">
                Show daily numbers as a table
              </summary>
              <div className="mt-2 max-h-80 overflow-auto">
                <table className="w-full text-left text-sm">
                  <caption className="sr-only">Daily runs and AI cost</caption>
                  <thead className="bg-blue-50 text-xs font-semibold text-blue-950">
                    <tr>
                      <th scope="col" className={th}>
                        Date
                      </th>
                      <th scope="col" className={th}>
                        Runs
                      </th>
                      <th scope="col" className={th}>
                        AI cost
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100">
                    {days.map((d) => (
                      <tr key={d.date}>
                        <td className="px-3 py-1">{d.date}</td>
                        <td className="px-3 py-1">{formatNumber(d.runs)}</td>
                        <td className="px-3 py-1">{formatMicros(d.llm_cost_micros)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          </Card>
          <section aria-labelledby="by-inst-heading">
            <h2 id="by-inst-heading" className="mb-2 text-lg font-semibold">
              By installation
            </h2>
            {usage.data.by_installation.length === 0 ? (
              <EmptyState>No runs in this period.</EmptyState>
            ) : (
              <div className="overflow-x-auto rounded-lg border border-gray-200 bg-white">
                <table className="w-full text-left text-sm">
                  <caption className="sr-only">Usage by installation</caption>
                  <thead className="bg-blue-50 text-xs font-semibold text-blue-950">
                    <tr>
                      <th scope="col" className={th}>
                        Installation
                      </th>
                      <th scope="col" className={th}>
                        Runs
                      </th>
                      <th scope="col" className={th}>
                        AI cost
                      </th>
                      <th scope="col" className={th}>
                        Avg per run
                      </th>
                      <th scope="col" className={th}>
                        <span className="sr-only">Export</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100">
                    {usage.data.by_installation.map((row) => {
                      const name = names.get(row.installation_id) ?? row.agent_slug;
                      return (
                        <tr key={row.installation_id}>
                          <td className="px-3 py-2 font-medium">{name}</td>
                          <td className="px-3 py-2">{formatNumber(row.runs)}</td>
                          <td className="px-3 py-2">{formatMicros(row.llm_cost_micros)}</td>
                          <td className="px-3 py-2">
                            {row.runs > 0
                              ? formatMicros(Math.round(row.llm_cost_micros / row.runs))
                              : "—"}
                          </td>
                          <td className="px-3 py-2 text-right">
                            <a
                              href={exportCsvUrl(range, row.installation_id)}
                              download
                              className="text-blue-800 underline"
                            >
                              CSV <span className="sr-only">for {name}</span>
                            </a>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      ) : null}
    </>
  );
}
