import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import type { InputRequest, InputRequestState, JsonObject } from "../../api/types";

/** Inbox badge refresh interval (08 §1: 10 s). */
export const INBOX_POLL_MS = 10_000;

/** `["inputRequests", {state}]`, newest first. */
export function useInputRequests(state: InputRequestState, options: { poll?: boolean } = {}) {
  return useQuery({
    queryKey: ["inputRequests", { state }],
    queryFn: () =>
      unwrap(api.GET("/api/v1/input-requests", { params: { query: { state, limit: 200 } } })),
    refetchInterval: options.poll ? INBOX_POLL_MS : false,
  });
}

/** Count of open input requests for the Approvals bell; refetched every 10 s. */
export function useOpenApprovalsCount(enabled: boolean) {
  return useQuery({
    queryKey: ["inputRequests", { state: "open" }],
    enabled,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/input-requests", { params: { query: { state: "open", limit: 200 } } }),
      ),
    refetchInterval: INBOX_POLL_MS,
    refetchIntervalInBackground: true,
    select: (page) => ({ count: page.items.length, more: page.next_cursor !== null }),
  });
}

export function fetchInputRequest(id: string) {
  return unwrap(
    api.GET("/api/v1/input-requests/{request_id}", { params: { path: { request_id: id } } }),
  );
}

export function useInputRequest(id: string | undefined, options: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: ["inputRequest", id],
    enabled: !!id && (options.enabled ?? true),
    queryFn: () => fetchInputRequest(id!),
  });
}

export function useAnswerInputRequest(request: InputRequest) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (answer: JsonObject) =>
      unwrap(
        api.POST("/api/v1/input-requests/{request_id}/answer", {
          params: { path: { request_id: request.id } },
          body: { answer },
        }),
      ),
    onSuccess: (answered) => {
      qc.setQueryData(["inputRequest", request.id], answered);
    },
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: ["inputRequests"] });
      void qc.invalidateQueries({ queryKey: ["inputRequest", request.id] });
      void qc.invalidateQueries({ queryKey: ["run", request.run_id] });
    },
  });
}
