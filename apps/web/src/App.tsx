import { useQuery } from "@tanstack/react-query";

/** Scaffold page: proves the SPA, the proxy and control-api are wired together. Replaced in P1-SP-05. */
export function App() {
  const health = useQuery({
    queryKey: ["health"],
    queryFn: async () => {
      const response = await fetch("/api/v1/healthz");
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return (await response.json()) as { status: string };
    },
  });

  return (
    <main className="mx-auto max-w-3xl p-8">
      <h1 className="text-3xl font-bold">AgentMkt</h1>
      <p className="mt-2 text-gray-700">Autonomous AI-Agent Marketplace — scaffold</p>
      <p className="mt-6" role="status">
        Control API:{" "}
        {health.isPending ? "checking…" : health.isError ? "unreachable" : health.data.status}
      </p>
    </main>
  );
}
