import { useState } from "react";

import type { Connection } from "../api/types";
import { AddConnectionForm } from "../components/AddConnectionForm";
import { ErrorBanner } from "../components/ErrorBanner";
import { Modal } from "../components/Modal";
import { useToast } from "../components/Toast";
import { Badge, Button, Card, EmptyState, PageHeader, Spinner, type Tone } from "../components/ui";
import { useConnections, useRevokeConnection } from "../features/connections/hooks";
import { formatDateTime, humanize } from "../lib/format";

const STATUS_TONE: Record<Connection["status"], Tone> = {
  active: "green",
  invalid: "red",
  revoked: "gray",
};

const th = "px-3 py-2";

/** `/connections` (P2): list, "Add Stripe test key", revoke (08 §2). */
export function ConnectionsPage() {
  const connections = useConnections();
  const revoke = useRevokeConnection();
  const toast = useToast();
  const [confirming, setConfirming] = useState<Connection | null>(null);
  const items = connections.data?.items ?? [];

  return (
    <>
      <PageHeader
        title="Connections"
        subtitle="Credentials that configurable agents use to work with your own accounts."
      />
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_360px]">
        <section aria-labelledby="conn-list-heading">
          <h2 id="conn-list-heading" className="mb-2 text-lg font-semibold">
            Your connections
          </h2>
          <ErrorBanner error={connections.error} />
          {connections.isPending ? (
            <Spinner />
          ) : items.length === 0 ? (
            <EmptyState>No connections yet. Add a Stripe test key to get started.</EmptyState>
          ) : (
            <div className="overflow-x-auto rounded-lg border border-gray-200 bg-white">
              <table className="w-full text-left text-sm">
                <caption className="sr-only">Connections</caption>
                <thead className="bg-blue-50 text-xs font-semibold text-blue-950">
                  <tr>
                    <th scope="col" className={th}>
                      Label
                    </th>
                    <th scope="col" className={th}>
                      Connector
                    </th>
                    <th scope="col" className={th}>
                      Key
                    </th>
                    <th scope="col" className={th}>
                      Status
                    </th>
                    <th scope="col" className={th}>
                      Verified
                    </th>
                    <th scope="col" className={th}>
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {items.map((c) => (
                    <tr key={c.id}>
                      <td className="px-3 py-2 font-medium">{c.label}</td>
                      <td className="px-3 py-2">{humanize(c.connector)}</td>
                      <td className="px-3 py-2 font-mono text-xs">{c.key_hint}</td>
                      <td className="px-3 py-2">
                        <Badge tone={STATUS_TONE[c.status]}>{humanize(c.status)}</Badge>
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap">
                        {formatDateTime(c.last_verified_at)}
                      </td>
                      <td className="px-3 py-2 text-right">
                        {c.status !== "revoked" && (
                          <Button variant="ghost" onClick={() => setConfirming(c)}>
                            Revoke <span className="sr-only">{c.label}</span>
                          </Button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
        <Card aria-labelledby="conn-add-heading">
          <h2 id="conn-add-heading" className="mb-3 text-lg font-semibold">
            Add Stripe test key
          </h2>
          <p className="mb-3 text-sm text-gray-800">
            Adding a key replaces your current Stripe connection.
          </p>
          <AddConnectionForm onAdded={() => toast("Connection added")} />
        </Card>
      </div>
      {confirming && (
        <Modal title={`Revoke "${confirming.label}"?`} onClose={() => setConfirming(null)}>
          <p className="text-sm text-gray-800">
            Configurable installations that use Stripe stop working until you add a new key.
          </p>
          <ErrorBanner error={revoke.error} />
          <div className="mt-4 flex justify-end gap-2">
            <Button onClick={() => setConfirming(null)}>Keep it</Button>
            <Button
              variant="danger"
              disabled={revoke.isPending}
              onClick={() =>
                revoke.mutate(confirming.id, {
                  onSuccess: () => {
                    toast("Connection revoked");
                    setConfirming(null);
                  },
                })
              }
            >
              {revoke.isPending ? "Revoking…" : "Revoke"}
            </Button>
          </div>
        </Modal>
      )}
    </>
  );
}
