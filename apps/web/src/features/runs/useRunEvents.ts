import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api, unwrap } from "../../api/client";
import { isTerminal, type Run, type RunEvent, type RunState } from "../../api/types";

export type StreamMode = "live" | "polling" | "closed";

export interface RunStateMessage {
  state: RunState;
  current_attempt: number;
  open_input_request_ids: string[];
}

export interface RunEventsOptions {
  /** SSE failures before a terminal state that switch to polling (08 §3.5: 3). */
  maxFailures?: number;
  /** Polling interval of the fallback (08 §3.5: 2 s). */
  pollMs?: number;
  /** Delay before re-opening an EventSource the browser gave up on. */
  reconnectMs?: number;
}

export function runEventsKey(runId: string) {
  return ["runEvents", runId] as const;
}

/** Appends events to `["runEvents", id]`, deduplicated by seq and kept in seq order. */
function mergeEvents(qc: QueryClient, runId: string, incoming: RunEvent[]): number {
  let last = 0;
  qc.setQueryData<RunEvent[]>(runEventsKey(runId), (prev = []) => {
    const seen = new Set(prev.map((e) => e.seq));
    const fresh = incoming.filter((e) => !seen.has(e.seq));
    const next = fresh.length ? [...prev, ...fresh].sort((a, b) => a.seq - b.seq) : prev;
    last = next.length ? next[next.length - 1]!.seq : 0;
    return next;
  });
  return last;
}

/** Applies a `run_state` message (or a full polled Run) to the cached run. */
function applyRunState(qc: QueryClient, runId: string, msg: RunStateMessage | Run): void {
  const previous = qc.getQueryData<Run>(["run", runId]);
  if ("id" in msg) {
    qc.setQueryData<Run>(["run", runId], msg);
  } else {
    qc.setQueryData<Run>(["run", runId], (run) =>
      run
        ? {
            ...run,
            state: msg.state,
            current_attempt: msg.current_attempt,
            open_input_request_ids: msg.open_input_request_ids,
          }
        : run,
    );
    // Times, cost, result and error only come with the full run.
    void qc.invalidateQueries({ queryKey: ["run", runId] });
  }
  const before = previous?.open_input_request_ids.join(",") ?? "";
  if (before !== msg.open_input_request_ids.join(",") || isTerminal(msg.state)) {
    void qc.invalidateQueries({ queryKey: ["inputRequests"] });
  }
  if (isTerminal(msg.state)) void qc.invalidateQueries({ queryKey: ["runs"] });
}

/**
 * Live run timeline (08 §3.5):
 * - subscribes to `GET /api/v1/runs/:id/stream?after_seq=<last>` with EventSource;
 * - `run_event` → append (dedupe by seq); `run_state` → update the header and refetch the run;
 * - a terminal `run_state` closes the EventSource immediately (otherwise the browser reconnects);
 * - 3 SSE failures before a terminal state → poll `GET /runs/:id/events?after_seq` every 2 s.
 */
export function useRunEvents(runId: string, options: RunEventsOptions = {}) {
  const { maxFailures = 3, pollMs = 2000, reconnectMs = 1000 } = options;
  const qc = useQueryClient();
  const [mode, setMode] = useState<StreamMode>("live");

  const { data: events = [] } = useQuery<RunEvent[]>({
    queryKey: runEventsKey(runId),
    // The cache is filled by the stream/poller below; this only reads it.
    queryFn: () => qc.getQueryData<RunEvent[]>(runEventsKey(runId)) ?? [],
    enabled: false,
    staleTime: Infinity,
  });

  useEffect(() => {
    let disposed = false;
    let terminal = false;
    let failures = 0;
    let lastSeq = (qc.getQueryData<RunEvent[]>(runEventsKey(runId)) ?? []).reduce(
      (max, e) => Math.max(max, e.seq),
      0,
    );
    let source: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const add = (items: RunEvent[]) => {
      if (items.length) lastSeq = Math.max(lastSeq, mergeEvents(qc, runId, items));
    };

    const finish = () => {
      terminal = true;
      source?.close();
      source = null;
      setMode("closed");
    };

    const poll = async () => {
      if (disposed || terminal) return;
      try {
        const page = await unwrap(
          api.GET("/api/v1/runs/{run_id}/events", {
            params: { path: { run_id: runId }, query: { after_seq: lastSeq, limit: 1000 } },
          }),
        );
        if (disposed) return;
        add(page.items);
        const run = await unwrap(
          api.GET("/api/v1/runs/{run_id}", { params: { path: { run_id: runId } } }),
        );
        if (disposed) return;
        applyRunState(qc, runId, run);
        if (isTerminal(run.state)) {
          finish();
          return;
        }
      } catch {
        // Keep polling: transient errors are expected while the stack restarts.
      }
      if (!disposed && !terminal) timer = setTimeout(() => void poll(), pollMs);
    };

    const startPolling = () => {
      source?.close();
      source = null;
      setMode("polling");
      void poll();
    };

    const connect = () => {
      if (disposed || terminal) return;
      const es = new EventSource(`/api/v1/runs/${runId}/stream?after_seq=${lastSeq}`);
      source = es;
      es.addEventListener("run_event", (message) => {
        failures = 0;
        try {
          add([JSON.parse((message as MessageEvent<string>).data) as RunEvent]);
        } catch {
          // Ignore malformed frames.
        }
      });
      es.addEventListener("run_state", (message) => {
        failures = 0;
        let msg: RunStateMessage;
        try {
          msg = JSON.parse((message as MessageEvent<string>).data) as RunStateMessage;
        } catch {
          return;
        }
        applyRunState(qc, runId, msg);
        if (isTerminal(msg.state)) finish();
      });
      es.onerror = () => {
        if (disposed || terminal || source !== es) return;
        failures += 1;
        if (failures >= maxFailures) {
          startPolling();
        } else if (es.readyState === EventSource.CLOSED) {
          // The browser only auto-reconnects after a dropped stream; after an HTTP error it
          // gives up, so re-open it ourselves (Last-Event-ID is replaced by after_seq).
          source = null;
          timer = setTimeout(connect, reconnectMs);
        }
      };
    };

    connect();
    return () => {
      disposed = true;
      source?.close();
      clearTimeout(timer);
    };
  }, [qc, runId, maxFailures, pollMs, reconnectMs]);

  return { events, mode };
}
