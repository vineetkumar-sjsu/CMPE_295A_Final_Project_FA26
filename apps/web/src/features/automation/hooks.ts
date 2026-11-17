import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import { ApiError } from "../../api/errors";
import type { KnowledgeDocument } from "../../api/types";

/** Schedules, webhooks and knowledge documents of one installation (P2, 08 §3.4). */

export function useSchedules(installationId: string) {
  return useQuery({
    queryKey: ["schedules", installationId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/installations/{installation_id}/schedules", {
          params: { path: { installation_id: installationId } },
        }),
      ),
  });
}

export function useCreateSchedule(installationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { cron: string; timezone: string; enabled: boolean }) =>
      unwrap(
        api.POST("/api/v1/installations/{installation_id}/schedules", {
          params: { path: { installation_id: installationId } },
          body,
        }),
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["schedules", installationId] }),
  });
}

export function useUpdateSchedule(installationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) =>
      unwrap(
        api.PATCH("/api/v1/schedules/{schedule_id}", {
          params: { path: { schedule_id: id } },
          body: { enabled },
        }),
      ),
    onSettled: () => void qc.invalidateQueries({ queryKey: ["schedules", installationId] }),
  });
}

export function useDeleteSchedule(installationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE("/api/v1/schedules/{schedule_id}", { params: { path: { schedule_id: id } } }),
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["schedules", installationId] }),
  });
}

export function useWebhooks(installationId: string) {
  return useQuery({
    queryKey: ["webhooks", installationId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/installations/{installation_id}/webhooks", {
          params: { path: { installation_id: installationId } },
        }),
      ),
  });
}

export function useCreateWebhook(installationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (connectSandbox: boolean) =>
      unwrap(
        api.POST("/api/v1/installations/{installation_id}/webhooks", {
          params: { path: { installation_id: installationId } },
          body: { connect_sandbox: connectSandbox },
        }),
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["webhooks", installationId] }),
  });
}

export function useDeleteWebhook(installationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/api/v1/webhooks/{webhook_id}", { params: { path: { webhook_id: id } } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["webhooks", installationId] }),
  });
}

/** Documents still being chunked and embedded are polled every 2 s. */
export const DOCUMENT_POLL_MS = 2000;

export function useDocuments(installationId: string) {
  return useQuery({
    queryKey: ["documents", installationId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/installations/{installation_id}/knowledge/documents", {
          params: { path: { installation_id: installationId } },
        }),
      ),
    refetchInterval: (q) =>
      q.state.data?.items.some((d) => d.state === "processing") ? DOCUMENT_POLL_MS : false,
  });
}

export function useUploadDocument(installationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (file: File): Promise<KnowledgeDocument> => {
      const form = new FormData();
      form.append("file", file);
      // openapi-fetch would JSON-encode the body; send the multipart form as is.
      const { data, error, response } = await api.POST(
        "/api/v1/installations/{installation_id}/knowledge/documents",
        {
          params: { path: { installation_id: installationId } },
          // WORKAROUND: the generated multipart body type is `{file: string}`; the real body is
          // the FormData returned by bodySerializer.
          body: { file: "" },
          bodySerializer: () => form,
        },
      );
      if (!response.ok) throw ApiError.from(error, response.status);
      return data as KnowledgeDocument;
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["documents", installationId] }),
  });
}

export function useDeleteDocument(installationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE("/api/v1/knowledge/documents/{document_id}", {
          params: { path: { document_id: id } },
        }),
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["documents", installationId] }),
  });
}
