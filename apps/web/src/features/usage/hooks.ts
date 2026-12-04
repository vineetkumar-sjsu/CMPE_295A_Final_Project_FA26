import { useInfiniteQuery, useQuery } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";

export interface DateRange {
  from: string;
  to: string;
}

/** `YYYY-MM-DD` in local time. */
export function isoDate(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** Default usage range: the last 30 days, today included (08 §2 `/usage`). */
export function last30Days(now = new Date()): DateRange {
  const from = new Date(now);
  from.setDate(from.getDate() - 29);
  return { from: isoDate(from), to: isoDate(now) };
}

/** `["usage", range]`. */
export function useUsage(range: DateRange) {
  return useQuery({
    queryKey: ["usage", range],
    enabled: !!range.from && !!range.to && range.from <= range.to,
    queryFn: () => unwrap(api.GET("/api/v1/usage/summary", { params: { query: range } })),
  });
}

/** Same-origin CSV download URL (`GET /runs/export.csv`, cookie-authenticated). */
export function exportCsvUrl(range: DateRange, installationId?: string): string {
  const q = new URLSearchParams({ from: range.from, to: range.to });
  if (installationId) q.set("installation_id", installationId);
  return `/api/v1/runs/export.csv?${q.toString()}`;
}

export interface AuditParams {
  action?: string;
  run_id?: string;
  from?: string;
  to?: string;
}

/** `["audit", params]`, paged with `next_cursor`. */
export function useAudit(params: AuditParams) {
  return useInfiniteQuery({
    queryKey: ["audit", params],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/audit", {
          params: { query: { ...params, limit: 50, cursor: pageParam } },
        }),
      ),
    getNextPageParam: (last) => last.next_cursor,
  });
}
