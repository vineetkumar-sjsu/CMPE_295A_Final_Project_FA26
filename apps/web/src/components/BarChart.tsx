import { useState } from "react";

export interface BarDatum {
  label: string;
  value: number;
}

/**
 * Small single-series daily bar chart (one measure per chart, no dual axis). Thin bars with a
 * rounded data end, recessive baseline, a hover/focus tooltip per bar, and a text summary for
 * screen readers. Callers also render the data as a table.
 */
export function BarChart({
  title,
  data,
  format,
  height = 140,
}: {
  title: string;
  data: BarDatum[];
  format: (value: number) => string;
  height?: number;
}) {
  const [active, setActive] = useState<number | null>(null);
  const max = Math.max(0, ...data.map((d) => d.value));
  const total = data.reduce((sum, d) => sum + d.value, 0);
  const peak = data.reduce<BarDatum | null>(
    (best, d) => (!best || d.value > best.value ? d : best),
    null,
  );
  const summary =
    data.length === 0
      ? `${title}: no data`
      : `${title}: ${data.length} days, total ${format(total)}, peak ${format(peak!.value)} on ${peak!.label}`;
  const current = active === null ? null : data[active];

  return (
    <figure className="m-0">
      <figcaption className="mb-1 flex flex-wrap items-baseline justify-between gap-2 text-sm">
        <span className="font-semibold text-gray-950">{title}</span>
        <span className="text-xs text-gray-700" aria-hidden="true">
          max {format(max)}
        </span>
      </figcaption>
      <div className="relative">
        <div
          role="img"
          aria-label={summary}
          className="flex items-end gap-[2px] border-b border-gray-300"
          style={{ height }}
          onMouseLeave={() => setActive(null)}
        >
          {data.map((d, i) => {
            const pct = max > 0 ? (d.value / max) * 100 : 0;
            return (
              <div
                key={d.label}
                className="flex h-full min-w-0 flex-1 items-end"
                onMouseEnter={() => setActive(i)}
              >
                <div
                  className={`w-full rounded-t-[4px] ${active === i ? "bg-blue-900" : "bg-blue-700"}`}
                  style={{ height: d.value > 0 ? `max(${pct}%, 2px)` : 0 }}
                />
              </div>
            );
          })}
        </div>
        {current && (
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -top-2 right-0 rounded-md bg-gray-900 px-2 py-1 text-xs text-white shadow"
          >
            {current.label}: {format(current.value)}
          </div>
        )}
      </div>
      {data.length > 0 && (
        <div className="mt-1 flex justify-between text-xs text-gray-700" aria-hidden="true">
          <span>{data[0]!.label}</span>
          <span>{data[data.length - 1]!.label}</span>
        </div>
      )}
    </figure>
  );
}
