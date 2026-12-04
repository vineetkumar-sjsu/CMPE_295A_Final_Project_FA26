import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import { ApiError } from "../../api/errors";

/** Version pages refetch every 3 s while a build or certification is in progress (08 §1). */
export const DEV_POLL_MS = 3000;

export function isVersionInProgress(v: { build_state: string; cert_state: string }): boolean {
  return (
    v.build_state === "pending" ||
    v.build_state === "building" ||
    v.cert_state === "pending" ||
    v.cert_state === "running"
  );
}

export function isBuilding(v: { build_state: string } | undefined): boolean {
  return !!v && (v.build_state === "pending" || v.build_state === "building");
}

export function useDevAgents() {
  return useQuery({
    queryKey: ["devAgents"],
    queryFn: () => unwrap(api.GET("/api/v1/developer/agents")),
  });
}

export function useDevAgent(slug: string | undefined) {
  return useQuery({
    queryKey: ["devAgent", slug],
    enabled: !!slug,
    queryFn: () =>
      unwrap(api.GET("/api/v1/developer/agents/{slug}", { params: { path: { slug: slug! } } })),
    refetchInterval: (q) =>
      q.state.data?.versions.some(isVersionInProgress) ? DEV_POLL_MS : false,
  });
}

export function useDevVersion(id: string | undefined) {
  return useQuery({
    queryKey: ["devVersion", id],
    enabled: !!id,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/developer/versions/{version_id}", {
          params: { path: { version_id: id! } },
        }),
      ),
    refetchInterval: (q) =>
      q.state.data && isVersionInProgress(q.state.data) ? DEV_POLL_MS : false,
  });
}

/** Full build log (text/plain). Refetched every 3 s while the build runs. */
export function useBuildLog(id: string | undefined, building: boolean) {
  return useQuery({
    queryKey: ["devVersion", id, "buildLog"],
    enabled: !!id,
    queryFn: async () => {
      const { data, error, response } = await api.GET(
        "/api/v1/developer/versions/{version_id}/build-log",
        { params: { path: { version_id: id! } }, parseAs: "text" },
      );
      if (!response.ok) {
        let body: unknown = error;
        if (typeof error === "string") {
          try {
            body = JSON.parse(error);
          } catch {
            body = null;
          }
        }
        throw ApiError.from(body, response.status);
      }
      return (data as string | undefined) ?? "";
    },
    refetchInterval: building ? DEV_POLL_MS : false,
  });
}

export function useSetListing(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (listed: boolean) =>
      unwrap(
        api.POST("/api/v1/developer/agents/{slug}/listing", {
          params: { path: { slug } },
          body: { listed },
        }),
      ),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: ["devAgents"] });
      void qc.invalidateQueries({ queryKey: ["devAgent", slug] });
    },
  });
}

export function useTokens() {
  return useQuery({
    queryKey: ["tokens"],
    queryFn: () => unwrap(api.GET("/api/v1/auth/tokens")),
  });
}

export function useCreateToken() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => unwrap(api.POST("/api/v1/auth/tokens", { body: { name } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["tokens"] }),
  });
}

export function useRevokeToken() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/api/v1/auth/tokens/{token_id}", { params: { path: { token_id: id } } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["tokens"] }),
  });
}
