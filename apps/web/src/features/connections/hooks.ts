import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";

/** `["connections"]`: the tenant's credentials (P2, 08 §2 `/connections`). */
export function useConnections() {
  return useQuery({
    queryKey: ["connections"],
    queryFn: () => unwrap(api.GET("/api/v1/connections")),
  });
}

/** Active connectors, e.g. `{"stripe"}`. */
export function activeConnectors(items: { connector: string; status: string }[] | undefined) {
  return new Set((items ?? []).filter((c) => c.status === "active").map((c) => c.connector));
}

function invalidateAfterConnectionChange(qc: ReturnType<typeof useQueryClient>) {
  void qc.invalidateQueries({ queryKey: ["connections"] });
  // Readiness (`connection:stripe`) of installations depends on connections.
  void qc.invalidateQueries({ queryKey: ["installations"] });
  void qc.invalidateQueries({ queryKey: ["installation"] });
}

export function useCreateConnection() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { label: string; api_key: string }) =>
      unwrap(api.POST("/api/v1/connections", { body: { connector: "stripe", ...body } })),
    onSuccess: () => invalidateAfterConnectionChange(qc),
  });
}

export function useRevokeConnection() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE("/api/v1/connections/{connection_id}", {
          params: { path: { connection_id: id } },
        }),
      ),
    onSuccess: () => invalidateAfterConnectionChange(qc),
  });
}
