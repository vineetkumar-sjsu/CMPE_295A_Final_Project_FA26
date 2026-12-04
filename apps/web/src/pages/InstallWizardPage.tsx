import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { isApiError } from "../api/errors";
import type { AgentDetail, DeliveryMode, JsonObject } from "../api/types";
import { ErrorBanner } from "../components/ErrorBanner";
import { PermissionList } from "../components/PermissionList";
import { SchemaForm } from "../components/SchemaForm";
import { useToast } from "../components/Toast";
import { Button, Card, LinkButton, PageHeader, Spinner } from "../components/ui";
import { useAgent } from "../features/catalog/hooks";
import { useCreateInstallation } from "../features/installations/hooks";
import { modeLabel } from "../lib/format";
import { MODE_EXPLANATIONS } from "./AgentDetailPage";

type StepId = "mode" | "permissions" | "settings" | "review";

const STEP_LABELS: Record<StepId, string> = {
  mode: "Mode",
  permissions: "Permissions",
  settings: "Settings",
  review: "Review",
};

/**
 * Steps shown only when relevant (08 §3.3): Mode only with 2+ modes; Settings only in
 * configurable mode. Connections and Policy are Phase 2.
 */
export function wizardSteps(modes: DeliveryMode[], mode: DeliveryMode): StepId[] {
  const steps: StepId[] = [];
  if (modes.length > 1) steps.push("mode");
  steps.push("permissions");
  if (mode === "configurable") steps.push("settings");
  steps.push("review");
  return steps;
}

function Wizard({ agent }: { agent: AgentDetail }) {
  const modes = agent.manifest.modes;
  const [mode, setMode] = useState<DeliveryMode>(modes[0] ?? "ready_to_use");
  const [stepIndex, setStepIndex] = useState(0);
  const [allowed, setAllowed] = useState(false);
  const [config, setConfig] = useState<JsonObject | undefined>(undefined);
  const install = useCreateInstallation();
  const navigate = useNavigate();
  const toast = useToast();

  const steps = wizardSteps(modes, mode);
  const step = steps[Math.min(stepIndex, steps.length - 1)]!;
  const capabilities = agent.manifest.permissions.map((p) => p.capability);
  const go = (id: StepId) => setStepIndex(Math.max(0, steps.indexOf(id)));
  const next = () => setStepIndex((i) => Math.min(i + 1, steps.length - 1));
  const back = () => setStepIndex((i) => Math.max(i - 1, 0));

  function submit() {
    install.mutate(
      {
        agent_slug: agent.slug,
        version_id: agent.latest_version?.id ?? null,
        mode,
        // Ready-to-use mode always sends an empty config (08 §3.3).
        config: mode === "configurable" ? (config ?? {}) : {},
        approved_permissions: capabilities,
      },
      {
        onSuccess: (inst) => {
          toast("Installed");
          navigate(`/installations/${inst.id}`);
        },
        onError: (error) => {
          if (isApiError(error, "CONFIG_INVALID") && mode === "configurable") go("settings");
        },
      },
    );
  }

  const configError = isApiError(install.error, "CONFIG_INVALID") ? install.error : null;

  return (
    <>
      <PageHeader
        title={`Install ${agent.name}`}
        subtitle={agent.latest_version ? `Version ${agent.latest_version.version}` : undefined}
        actions={<LinkButton to={`/marketplace/${agent.slug}`}>Cancel</LinkButton>}
      />
      <nav aria-label="Install steps" className="mb-6">
        <ol className="flex flex-wrap gap-2 text-sm">
          {steps.map((id, i) => (
            <li
              key={id}
              aria-current={id === step ? "step" : undefined}
              className={`rounded-full px-3 py-1 ${
                id === step
                  ? "bg-blue-700 text-white"
                  : i < steps.indexOf(step)
                    ? "bg-blue-50 text-blue-900"
                    : "bg-gray-100 text-gray-800"
              }`}
            >
              {i + 1}. {STEP_LABELS[id]}
            </li>
          ))}
        </ol>
      </nav>

      <Card className="max-w-3xl">
        {step === "mode" && (
          <fieldset>
            <legend className="mb-3 text-lg font-semibold">How do you want to use it?</legend>
            <div className="grid gap-3 sm:grid-cols-2">
              {modes.map((m) => (
                <label
                  key={m}
                  className={`flex cursor-pointer gap-3 rounded-lg border p-4 ${
                    mode === m ? "border-blue-700 ring-2 ring-blue-700" : "border-gray-300"
                  }`}
                >
                  <input
                    type="radio"
                    name="mode"
                    value={m}
                    checked={mode === m}
                    onChange={() => setMode(m)}
                    className="mt-1"
                  />
                  <span>
                    <span className="block font-medium text-gray-950">{modeLabel(m)}</span>
                    <span className="block text-sm text-gray-800">{MODE_EXPLANATIONS[m]}</span>
                  </span>
                </label>
              ))}
            </div>
            <div className="mt-6 flex justify-end">
              <Button variant="primary" onClick={next}>
                Next
              </Button>
            </div>
          </fieldset>
        )}

        {step === "permissions" && (
          <div>
            <h2 className="mb-3 text-lg font-semibold">What {agent.name} will be able to do</h2>
            <PermissionList permissions={agent.manifest.permissions} />
            <label className="mt-6 flex items-start gap-2 text-sm font-medium text-gray-950">
              <input
                type="checkbox"
                required
                checked={allowed}
                onChange={(e) => setAllowed(e.target.checked)}
                className="mt-0.5"
              />
              I allow {agent.name} to do the above on my behalf.
            </label>
            <div className="mt-6 flex justify-between">
              <Button onClick={back} disabled={stepIndex === 0}>
                Back
              </Button>
              <Button variant="primary" onClick={next} disabled={!allowed}>
                Next
              </Button>
            </div>
          </div>
        )}

        {step === "settings" && (
          <div>
            <h2 className="mb-3 text-lg font-semibold">Settings</h2>
            <SchemaForm
              schema={agent.manifest.configuration_schema}
              formData={config}
              onChange={setConfig}
              serverError={configError}
              serverErrorPrefix="config"
              idPrefix="config"
              onSubmit={(data) => {
                setConfig(data);
                next();
              }}
            >
              <div className="mt-6 flex justify-between">
                <Button onClick={back}>Back</Button>
                <Button type="submit" variant="primary">
                  Next
                </Button>
              </div>
            </SchemaForm>
          </div>
        )}

        {step === "review" && (
          <div>
            <h2 className="mb-3 text-lg font-semibold">Review</h2>
            <dl className="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-2 text-sm">
              <dt className="font-medium text-gray-700">Agent</dt>
              <dd>
                {agent.name} {agent.latest_version && `v${agent.latest_version.version}`}
              </dd>
              <dt className="font-medium text-gray-700">Mode</dt>
              <dd>{modeLabel(mode)}</dd>
              <dt className="font-medium text-gray-700">Permissions</dt>
              <dd>{agent.manifest.permissions.map((p) => p.title).join(", ") || "None"}</dd>
              {mode === "configurable" && config && (
                <>
                  <dt className="font-medium text-gray-700">Settings</dt>
                  <dd>
                    <ul>
                      {Object.entries(config).map(([k, v]) => (
                        <li key={k}>
                          {String(
                            (
                              agent.manifest.configuration_schema.properties as
                                Record<string, { title?: string }> | undefined
                            )?.[k]?.title ?? k,
                          )}
                          : <span className="font-mono">{JSON.stringify(v)}</span>
                        </li>
                      ))}
                    </ul>
                  </dd>
                </>
              )}
            </dl>
            <ErrorBanner error={install.error} title="Install failed" />
            {isApiError(install.error, "ALREADY_INSTALLED") && (
              <p className="text-sm">
                <Link to="/installations" className="text-blue-800 underline">
                  Go to your installations
                </Link>
              </p>
            )}
            <div className="mt-6 flex justify-between">
              <Button onClick={back} disabled={stepIndex === 0 || install.isPending}>
                Back
              </Button>
              <Button variant="primary" onClick={submit} disabled={install.isPending}>
                {install.isPending ? "Installing…" : "Install"}
              </Button>
            </div>
          </div>
        )}
      </Card>
    </>
  );
}

export function InstallWizardPage() {
  const { slug } = useParams();
  const agent = useAgent(slug);
  if (agent.isPending) return <Spinner />;
  if (agent.isError) return <ErrorBanner error={agent.error} title="Could not load this agent" />;
  return <Wizard agent={agent.data} />;
}
