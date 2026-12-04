import { useState, type FormEvent } from "react";

import { fieldErrorMap } from "../api/errors";
import type { ApiToken, ApiTokenCreated } from "../api/types";
import { ErrorBanner } from "../components/ErrorBanner";
import { TextField } from "../components/Field";
import { Modal } from "../components/Modal";
import { useToast } from "../components/Toast";
import { Badge, Button, Card, EmptyState, PageHeader, Spinner } from "../components/ui";
import { useCreateToken, useRevokeToken, useTokens } from "../features/developer/hooks";
import { formatDateTime } from "../lib/format";

function CreatedTokenModal({ token, onClose }: { token: ApiTokenCreated; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(token.token);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }
  return (
    <Modal title="Your new API token" onClose={onClose}>
      <p className="mb-3 text-sm text-gray-800">
        Copy <span className="font-medium">{token.name}</span> now. It is shown only once and cannot
        be retrieved later.
      </p>
      <label htmlFor="new-token" className="mb-1 block text-sm font-medium text-gray-900">
        Token
      </label>
      <div className="flex gap-2">
        <input
          id="new-token"
          readOnly
          value={token.token}
          onFocus={(e) => e.currentTarget.select()}
          className="block w-full rounded-md border border-gray-400 bg-gray-50 px-3 py-2 font-mono text-sm"
        />
        <Button variant="primary" onClick={() => void copy()}>
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      <p role="status" className="mt-1 h-5 text-xs text-gray-700">
        {copied ? "Copied to the clipboard." : ""}
      </p>
      <div className="mt-4 flex justify-end">
        <Button onClick={onClose}>Done</Button>
      </div>
    </Modal>
  );
}

function RevokeModal({ token, onClose }: { token: ApiToken; onClose: () => void }) {
  const revoke = useRevokeToken();
  const toast = useToast();
  return (
    <Modal title={`Revoke "${token.name}"?`} onClose={onClose}>
      <p className="text-sm text-gray-800">
        Anything using this token (the CLI, CI jobs) stops working immediately.
      </p>
      <ErrorBanner error={revoke.error} />
      <div className="mt-4 flex justify-end gap-2">
        <Button onClick={onClose}>Keep it</Button>
        <Button
          variant="danger"
          disabled={revoke.isPending}
          onClick={() =>
            revoke.mutate(token.id, {
              onSuccess: () => {
                toast("Token revoked");
                onClose();
              },
            })
          }
        >
          {revoke.isPending ? "Revoking…" : "Revoke"}
        </Button>
      </div>
    </Modal>
  );
}

/** `/developer/tokens`: create (shown once), list, revoke (08 §2). */
export function TokensPage() {
  const tokens = useTokens();
  const create = useCreateToken();
  const [name, setName] = useState("");
  const [created, setCreated] = useState<ApiTokenCreated | null>(null);
  const [revoking, setRevoking] = useState<ApiToken | null>(null);

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) return;
    create.mutate(name.trim(), {
      onSuccess: (token) => {
        setCreated(token);
        setName("");
      },
    });
  }

  return (
    <>
      <PageHeader
        title="API tokens"
        subtitle="Tokens let the agentmkt CLI and CI publish on your behalf."
      />
      <Card className="mb-6 max-w-xl">
        <h2 className="mb-3 text-lg font-semibold">Create a token</h2>
        <form onSubmit={onSubmit} className="flex flex-col gap-2 sm:flex-row sm:items-start">
          <div className="flex-1">
            <TextField
              label="Token name"
              value={name}
              required
              maxLength={100}
              placeholder="e.g. github-actions"
              onChange={(e) => setName(e.target.value)}
              error={fieldErrorMap(create.error).name}
            />
          </div>
          <Button
            type="submit"
            variant="primary"
            className="sm:mt-6"
            disabled={create.isPending || !name.trim()}
          >
            {create.isPending ? "Creating…" : "Create token"}
          </Button>
        </form>
        <ErrorBanner error={fieldErrorMap(create.error).name ? null : create.error} />
      </Card>

      <h2 className="mb-2 text-lg font-semibold">Your tokens</h2>
      <ErrorBanner error={tokens.error} />
      {tokens.isPending ? (
        <Spinner />
      ) : tokens.data && tokens.data.items.length === 0 ? (
        <EmptyState>No tokens yet.</EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-gray-200 bg-white">
          <table className="w-full text-left text-sm">
            <caption className="sr-only">API tokens</caption>
            <thead className="bg-gray-50 text-xs text-gray-700 uppercase">
              <tr>
                <th scope="col" className="px-3 py-2">
                  Name
                </th>
                <th scope="col" className="px-3 py-2">
                  Token
                </th>
                <th scope="col" className="px-3 py-2">
                  Created
                </th>
                <th scope="col" className="px-3 py-2">
                  Last used
                </th>
                <th scope="col" className="px-3 py-2 text-right">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {tokens.data?.items.map((t) => (
                <tr key={t.id}>
                  <td className="px-3 py-2 font-medium">{t.name}</td>
                  <td className="px-3 py-2 font-mono">{t.prefix}…</td>
                  <td className="px-3 py-2">{formatDateTime(t.created_at)}</td>
                  <td className="px-3 py-2">
                    {t.last_used_at ? formatDateTime(t.last_used_at) : "Never"}
                  </td>
                  <td className="px-3 py-2 text-right">
                    {t.revoked_at ? (
                      <Badge>Revoked</Badge>
                    ) : (
                      <Button
                        variant="danger"
                        onClick={() => setRevoking(t)}
                        aria-label={`Revoke ${t.name}`}
                      >
                        Revoke
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {created && (
        <CreatedTokenModal
          token={created}
          onClose={() => {
            // Drop every copy of the raw token: it is shown once only.
            setCreated(null);
            create.reset();
          }}
        />
      )}
      {revoking && <RevokeModal token={revoking} onClose={() => setRevoking(null)} />}
    </>
  );
}
