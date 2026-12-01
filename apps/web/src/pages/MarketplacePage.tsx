import { useId, useState } from "react";
import { useSearchParams } from "react-router";

import { AgentCard } from "../components/AgentCard";
import { ErrorBanner } from "../components/ErrorBanner";
import { Button, EmptyState, PageHeader, Spinner, inputClass } from "../components/ui";
import { useCatalog, useCategories, type CatalogParams } from "../features/catalog/hooks";
import { useDebounced } from "../lib/misc";

/** Search is debounced by 300 ms before it becomes the `q` query param (08 §2). */
export const SEARCH_DEBOUNCE_MS = 300;

function chipClass(active: boolean): string {
  return `rounded-full border px-3 py-1 text-sm font-medium ${
    active
      ? "border-blue-700 bg-blue-700 text-white shadow-sm shadow-blue-900/20"
      : "border-gray-300 bg-white text-gray-900 hover:border-blue-300 hover:bg-blue-50"
  }`;
}

export function MarketplacePage() {
  const [search, setSearch] = useSearchParams();
  const [q, setQ] = useState(search.get("q") ?? "");
  const debouncedQ = useDebounced(q.trim(), SEARCH_DEBOUNCE_MS);
  const ids = { search: useId(), mode: useId(), pricing: useId(), sort: useId() };

  const category = search.get("category") ?? "";
  const mode = search.get("mode") ?? "";
  const pricing = search.get("pricing_model") ?? "";
  const sort = search.get("sort") ?? "relevance";

  const params: CatalogParams = {
    ...(debouncedQ ? { q: debouncedQ } : {}),
    ...(category ? { category } : {}),
    ...(mode ? { mode: mode as CatalogParams["mode"] } : {}),
    ...(pricing ? { pricing_model: pricing as CatalogParams["pricing_model"] } : {}),
    sort: sort as CatalogParams["sort"],
  };
  const catalog = useCatalog(params);
  const categories = useCategories();

  function setParam(key: string, value: string) {
    setSearch(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (value) next.set(key, value);
        else next.delete(key);
        return next;
      },
      { replace: true },
    );
  }

  const agents = catalog.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <>
      <PageHeader title="Marketplace" subtitle="Find an agent for your business and install it." />
      <div className="mb-4 grid gap-3 md:grid-cols-[1fr_auto_auto_auto]">
        <div>
          <label htmlFor={ids.search} className="mb-1 block text-sm font-medium text-gray-900">
            Search agents
          </label>
          <input
            id={ids.search}
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="e.g. support, refunds, pricing"
            className={inputClass}
          />
        </div>
        <div>
          <label htmlFor={ids.mode} className="mb-1 block text-sm font-medium text-gray-900">
            Mode
          </label>
          <select
            id={ids.mode}
            value={mode}
            onChange={(e) => setParam("mode", e.target.value)}
            className={inputClass}
          >
            <option value="">Any mode</option>
            <option value="ready_to_use">Ready to use</option>
            <option value="configurable">Configurable</option>
          </select>
        </div>
        <div>
          <label htmlFor={ids.pricing} className="mb-1 block text-sm font-medium text-gray-900">
            Pricing
          </label>
          <select
            id={ids.pricing}
            value={pricing}
            onChange={(e) => setParam("pricing_model", e.target.value)}
            className={inputClass}
          >
            <option value="">Any price</option>
            <option value="free">Free</option>
            <option value="per_run">Per run</option>
            <option value="monthly">Monthly</option>
          </select>
        </div>
        <div>
          <label htmlFor={ids.sort} className="mb-1 block text-sm font-medium text-gray-900">
            Sort by
          </label>
          <select
            id={ids.sort}
            value={sort}
            onChange={(e) => setParam("sort", e.target.value === "relevance" ? "" : e.target.value)}
            className={inputClass}
          >
            <option value="relevance">Relevance</option>
            <option value="reliability">Reliability</option>
            <option value="newest">Newest</option>
          </select>
        </div>
      </div>

      <div role="group" aria-label="Categories" className="mb-6 flex flex-wrap gap-2">
        <button
          type="button"
          aria-pressed={!category}
          className={chipClass(!category)}
          onClick={() => setParam("category", "")}
        >
          All
        </button>
        {categories.data?.items.map((c) => (
          <button
            key={c.id}
            type="button"
            aria-pressed={category === c.id}
            className={chipClass(category === c.id)}
            onClick={() => setParam("category", category === c.id ? "" : c.id)}
          >
            {c.title} <span className="opacity-75">({c.agent_count})</span>
          </button>
        ))}
      </div>

      <ErrorBanner error={catalog.error} />
      {catalog.isPending ? (
        <Spinner label="Loading agents…" />
      ) : agents.length === 0 ? (
        <EmptyState>No agents match your filters.</EmptyState>
      ) : (
        <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-label="Agents">
          {agents.map((agent) => (
            <li key={agent.id}>
              <AgentCard agent={agent} />
            </li>
          ))}
        </ul>
      )}
      {catalog.hasNextPage && (
        <div className="mt-6 text-center">
          <Button
            onClick={() => void catalog.fetchNextPage()}
            disabled={catalog.isFetchingNextPage}
          >
            {catalog.isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        </div>
      )}
    </>
  );
}
