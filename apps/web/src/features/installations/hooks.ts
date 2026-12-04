import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import type { components } from "../../api/schema";
import type { DeliveryMode, Installation, JsonObject, Policy } from "../../api/types";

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
  /** P2: the policy editor's result (08 §3.3 step 5). */
  policy?: Policy | null;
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
    mutationFn: (body: components["schemas"]["InstallationPatch"]) =>
      unwrap(
        api.PATCH("/api/v1/installations/{installation_id}", {
          params: { path: { installation_id: id } },
          body,
        }),
      ),
    onSuccess: (inst) => {
      qc.setQueryData(["installation", id], inst);
      void qc.invalidateQueries({ queryKey: ["installations"] });
      void qc.invalidateQueries({ queryKey: ["policy", id] });
    },
  });
}

/** P2: pause (cancels running runs, blocks actions within 5 s) or resume (08 §3.4). */
export function useSetPaused(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (paused: boolean) =>
      unwrap(
        paused
          ? api.POST("/api/v1/installations/{installation_id}/pause", {
              params: { path: { installation_id: id } },
            })
          : api.POST("/api/v1/installations/{installation_id}/resume", {
              params: { path: { installation_id: id } },
            }),
      ),
    onSuccess: (inst) => {
      qc.setQueryData(["installation", id], inst);
      void qc.invalidateQueries({ queryKey: ["installations"] });
      void qc.invalidateQueries({ queryKey: ["runs"] });
    },
  });
}

/** `["policy", installationId]`: the policy plus `effective_rules` (incl. platform rules). */
export function usePolicy(id: string) {
  return useQuery({
    queryKey: ["policy", id],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/installations/{installation_id}/policy", {
          params: { path: { installation_id: id } },
        }),
      ),
  });
}

export function usePutPolicy(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (policy: Policy) =>
      unwrap(
        api.PUT("/api/v1/installations/{installation_id}/policy", {
          params: { path: { installation_id: id } },
          body: { policy },
        }),
      ),
    onSuccess: (data) => {
      qc.setQueryData(["policy", id], data);
      void qc.invalidateQueries({ queryKey: ["installation", id] });
      void qc.invalidateQueries({ queryKey: ["spendToday", id] });
    },
  });
}

export function useSpendToday(id: string) {
  return useQuery({
    queryKey: ["spendToday", id],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/installations/{installation_id}/spend-today", {
          params: { path: { installation_id: id } },
        }),
      ),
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
