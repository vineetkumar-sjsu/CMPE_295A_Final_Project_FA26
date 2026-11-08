import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import type { DeliveryMode, Installation, JsonObject } from "../../api/types";

export function useInstallations() {
  return useQuery({
    queryKey: ["installations"],
    queryFn: () => unwrap(api.GET("/api/v1/installations", { params: { query: { limit: 200 } } })),
  });
}

export function useInstallation(id: string | undefined) {
  return useQuery({
    queryKey: ["installation", id],
    enabled: !!id,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/installations/{installation_id}", {
          params: { path: { installation_id: id! } },
        }),
      ),
  });
}

export interface InstallInput {
  agent_slug: string;
  version_id?: string | null;
  mode: DeliveryMode;
  config: JsonObject;
  approved_permissions: string[];
}

export function useCreateInstallation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: InstallInput) => unwrap(api.POST("/api/v1/installations", { body })),
    onSuccess: (inst) => {
      qc.setQueryData(["installation", inst.id], inst);
      void qc.invalidateQueries({ queryKey: ["installations"] });
      void qc.invalidateQueries({ queryKey: ["catalog"] });
      void qc.invalidateQueries({ queryKey: ["agent", inst.agent.slug] });
    },
  });
}

export function usePatchInstallation(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { config: JsonObject }) =>
      unwrap(
        api.PATCH("/api/v1/installations/{installation_id}", {
          params: { path: { installation_id: id } },
          body,
        }),
      ),
    onSuccess: (inst) => {
      qc.setQueryData(["installation", id], inst);
      void qc.invalidateQueries({ queryKey: ["installations"] });
    },
  });
}

export function useDeleteInstallation(inst: Installation) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.DELETE("/api/v1/installations/{installation_id}", {
          params: { path: { installation_id: inst.id } },
        }),
      ),
    onSuccess: () => {
      qc.removeQueries({ queryKey: ["installation", inst.id] });
      void qc.invalidateQueries({ queryKey: ["installations"] });
      void qc.invalidateQueries({ queryKey: ["catalog"] });
      void qc.invalidateQueries({ queryKey: ["agent", inst.agent.slug] });
    },
  });
}

export function useStartRun(installationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: JsonObject | null) =>
      unwrap(
        api.POST("/api/v1/installations/{installation_id}/runs", {
          params: { path: { installation_id: installationId } },
          body: { input },
        }),
      ),
    onSuccess: (run) => {
      qc.setQueryData(["run", run.id], run);
      void qc.invalidateQueries({ queryKey: ["runs"] });
    },
  });
}

/** "Enabled" / "Paused" / "Not ready" (08 §2 `/installations`). */
export function installationStatus(inst: Installation): {
  label: string;
  tone: "green" | "gray" | "amber";
} {
  if (!inst.enabled) return { label: "Paused", tone: "gray" };
  if (!inst.readiness.ready) return { label: "Not ready", tone: "amber" };
  return { label: "Enabled", tone: "green" };
}
