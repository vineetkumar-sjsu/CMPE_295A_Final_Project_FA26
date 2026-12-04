import { useInfiniteQuery, useQuery } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import type { ToolDescriptorView } from "../../api/types";

export interface CatalogParams {
  q?: string;
  category?: string;
  mode?: "ready_to_use" | "configurable";
  pricing_model?: "free" | "per_run" | "monthly";
  sort?: "relevance" | "reliability" | "newest";
}

/** `["catalog", params]`, paged with `next_cursor`. */
export function useCatalog(params: CatalogParams) {
  return useInfiniteQuery({
    queryKey: ["catalog", params],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/catalog/agents", {
          params: { query: { ...params, limit: 24, cursor: pageParam } },
        }),
      ),
    getNextPageParam: (last) => last.next_cursor,
  });
}

export function useAgent(slug: string | undefined) {
  return useQuery({
    queryKey: ["agent", slug],
    enabled: !!slug,
    queryFn: () =>
      unwrap(api.GET("/api/v1/catalog/agents/{slug}", { params: { path: { slug: slug! } } })),
  });
}

/** P2 certification report of a listed version (08 §3.7, public view). */
export function useCertification(slug: string | undefined, version: string | undefined) {
  return useQuery({
    queryKey: ["certification", slug, version],
    enabled: !!slug && !!version,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/catalog/agents/{slug}/versions/{version}/certification", {
          params: { path: { slug: slug!, version: version! } },
        }),
      ),
  });
}

export function useCategories() {
  return useQuery({
    queryKey: ["categories"],
    queryFn: () => unwrap(api.GET("/api/v1/catalog/categories")),
    staleTime: 5 * 60_000,
  });
}

/** `["tools"]`: tool titles for permissions and the run timeline. */
export function useTools() {
  return useQuery({
    queryKey: ["tools"],
    queryFn: () => unwrap(api.GET("/api/v1/tools")),
    staleTime: 10 * 60_000,
    select: (data) => {
      const byName: Record<string, ToolDescriptorView> = {};
      for (const tool of data.items) byName[tool.name] = tool;
      return byName;
    },
  });
}
