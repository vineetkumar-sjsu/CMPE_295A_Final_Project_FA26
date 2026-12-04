import { useState } from "react";
import { useNavigate } from "react-router";

import type { Installation, JsonObject } from "../api/types";
import { useAgent } from "../features/catalog/hooks";
import { useStartRun } from "../features/installations/hooks";
import { ErrorBanner } from "./ErrorBanner";
import { Modal } from "./Modal";
import { SchemaForm } from "./SchemaForm";
import { Button, type ButtonVariant } from "./ui";

/**
 * "Run now" (08 §3.4): if the agent's manifest has an `input_schema`, ask for the input in a
 * modal rjsf form first; then `POST /installations/:id/runs` and open the run page.
 */
export function RunNowButton({
  installation,
  variant = "primary",
}: {
  installation: Installation;
  variant?: ButtonVariant;
}) {
  // The installation does not carry its manifest; the catalog detail does (latest listed version).
  const agent = useAgent(installation.agent.slug);
  const start = useStartRun(installation.id);
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const inputSchema = agent.data?.manifest.input_schema ?? null;

  function run(input: JsonObject | null) {
    start.mutate(input, { onSuccess: (r) => navigate(`/runs/${r.id}`) });
  }

  // Wait for the manifest so an input_schema is never skipped (internal agents 404 → no input).
  const disabled =
    !installation.enabled || !installation.readiness.ready || start.isPending || agent.isPending;

  return (
    <>
      <Button
        variant={variant}
        disabled={disabled}
        onClick={() => (inputSchema ? setOpen(true) : run(null))}
      >
        {start.isPending ? (
          "Starting…"
        ) : (
          // Accessible name "Run <agent> now" while the visible label stays "Run now".
          <span>
            Run <span className="sr-only">{installation.agent.name}</span> now
          </span>
        )}
      </Button>
      {!open && <ErrorBanner error={start.error} />}
      {open && inputSchema && (
        <Modal title={`Run ${installation.agent.name}`} onClose={() => setOpen(false)}>
          <ErrorBanner error={start.error} />
          <SchemaForm
            schema={inputSchema}
            idPrefix="run-input"
            serverError={start.error}
            serverErrorPrefix="input"
            onSubmit={run}
          >
            <div className="mt-4 flex justify-end gap-2">
              <Button onClick={() => setOpen(false)}>Cancel</Button>
              <Button type="submit" variant="primary" disabled={start.isPending}>
                {start.isPending ? "Starting…" : "Start run"}
              </Button>
            </div>
          </SchemaForm>
        </Modal>
      )}
    </>
  );
}
