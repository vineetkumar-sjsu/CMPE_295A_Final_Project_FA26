import { useState, type FormEvent } from "react";

import { fieldErrorMap, isApiError } from "../api/errors";
import type { Connection } from "../api/types";
import { useCreateConnection } from "../features/connections/hooks";
import { ErrorBanner } from "./ErrorBanner";
import { TextField } from "./Field";
import { Button } from "./ui";

export const STRIPE_KEY_HELP =
  "Use a Stripe test-mode key (sk_test_… or, better, a restricted rk_test_… key with Charges " +
  "read, Customers read and Refunds write). Live keys are rejected. The key is encrypted by " +
  "the platform and is never shown again; only a hint is kept.";

/**
 * "Add Stripe test key" form (08 §2 `/connections`, §3.3 step 3). Posting replaces an existing
 * Stripe connection. The key is cleared from state as soon as the request finishes.
 */
export function AddConnectionForm({
  onAdded,
  submitLabel = "Add Stripe test key",
}: {
  onAdded?: (connection: Connection) => void;
  submitLabel?: string;
}) {
  const [label, setLabel] = useState("Stripe test account");
  const [apiKey, setApiKey] = useState("");
  const create = useCreateConnection();
  const fields = fieldErrorMap(create.error);
  const keyError =
    fields.api_key ??
    (isApiError(create.error, "LIVE_KEY_NOT_ALLOWED") ||
    isApiError(create.error, "CREDENTIAL_INVALID")
      ? create.error.message
      : undefined);

  function submit(event: FormEvent) {
    event.preventDefault();
    create.mutate(
      { label: label.trim(), api_key: apiKey.trim() },
      {
        onSuccess: (connection) => {
          setApiKey("");
          onAdded?.(connection);
        },
      },
    );
  }

  return (
    <form onSubmit={submit} noValidate aria-label="Add Stripe test key">
      <TextField
        label="Label"
        value={label}
        onChange={(e) => setLabel(e.target.value)}
        maxLength={100}
        required
        error={fields.label}
      />
      <TextField
        label="Stripe test secret key"
        type="password"
        autoComplete="off"
        spellCheck={false}
        value={apiKey}
        onChange={(e) => setApiKey(e.target.value)}
        placeholder="rk_test_…"
        required
        error={keyError}
        help={STRIPE_KEY_HELP}
      />
      {!keyError && <ErrorBanner error={create.error} />}
      <Button
        type="submit"
        variant="primary"
        disabled={create.isPending || !apiKey.trim() || !label.trim()}
      >
        {create.isPending ? "Verifying key…" : submitLabel}
      </Button>
    </form>
  );
}
