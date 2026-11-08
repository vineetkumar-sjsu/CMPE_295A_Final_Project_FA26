import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import type { RunState } from "../../api/types";

export interface RunListParams {
  installation_id?: string;
  state?: string;
  trigger?: string;
  limit?: number;
}

/** `["runs", params]`, paged with `next_cursor`. */
export function useRuns(params: RunListParams) {
  return useInfiniteQuery({
    queryKey: ["runs", params],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/runs", {
          params: { query: { limit: 50, ...params, cursor: pageParam } },
        }),
      ),
    getNextPageParam: (last) => last.next_cursor,
  });
}

/** Latest run of an installation (first page item of `["runs", {installation_id, limit: 1}]`). */
export function useLatestRun(installationId: string) {
  return useQuery({
    queryKey: ["runs", { installation_id: installationId, limit: 1 }],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/runs", {
          params: { query: { installation_id: installationId, limit: 1 } },
        }),
      ),
    select: (page) => page.items[0] ?? null,
  });
}

export function useRun(id: string | undefined) {
  return useQuery({
    queryKey: ["run", id],
    enabled: !!id,
    queryFn: () => unwrap(api.GET("/api/v1/runs/{run_id}", { params: { path: { run_id: id! } } })),
  });
}

export function useCancelRun(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () =>
      unwrap(api.POST("/api/v1/runs/{run_id}/cancel", { params: { path: { run_id: id } } })),
    onSuccess: (run) => {
      qc.setQueryData(["run", id], run);
      void qc.invalidateQueries({ queryKey: ["runs"] });
    },
  });
}

export const RUN_STATES: RunState[] = [
  "queued",
  "preparing",
  "running",
  "waiting_input",
  "cancelling",
  "succeeded",
  "failed",
  "cancelled",
];

export const TRIGGERS = ["manual", "schedule", "webhook", "agent"] as const;
