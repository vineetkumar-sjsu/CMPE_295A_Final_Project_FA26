import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { isApiError } from "../api/errors";
import type { AgentDetail, DeliveryMode, JsonObject, ManifestView } from "../api/types";
import { AddConnectionForm } from "../components/AddConnectionForm";
import { ErrorBanner } from "../components/ErrorBanner";
import { PermissionList } from "../components/PermissionList";
import { PolicyEditor, sideEffectTools } from "../components/PolicyEditor";
import { SchemaForm } from "../components/SchemaForm";
import { useToast } from "../components/Toast";
import { Badge, Button, Card, LinkButton, PageHeader, Spinner } from "../components/ui";
import { useAgent, useTools } from "../features/catalog/hooks";
import { activeConnectors, useConnections } from "../features/connections/hooks";
import { useCreateInstallation } from "../features/installations/hooks";
import { humanize, modeLabel } from "../lib/format";
import {
  floorToolsIn,
  formToPolicy,
  policyErrorsFromPaths,
  policyRuleTexts,
  policyToForm,
  toolNamesFromCapabilities,
  validatePolicyForm,
  type PolicyForm,
} from "../lib/policy";
import { MODE_EXPLANATIONS } from "./AgentDetailPage";

type StepId = "mode" | "permissions" | "connections" | "settings" | "policy" | "review";

const STEP_LABELS: Record<StepId, string> = {
  mode: "Mode",
  permissions: "Permissions",
  connections: "Connections",
  settings: "Settings",
  policy: "Policy",
  review: "Review",
};

/** The policy step is relevant when the agent can change data or ships a default policy. */
export function hasPolicyStep(manifest: ManifestView): boolean {
  return manifest.default_policy != null || manifest.permissions.some((p) => p.side_effect);
}

/**
 * Steps shown only when relevant (08 §3.3): Mode only with 2+ modes; Connections only in
 * configurable mode with `required_connections`; Settings only in configurable mode; Policy
 * when the agent has actions that change data (or a default policy).
 */
export function wizardSteps(manifest: ManifestView, mode: DeliveryMode): StepId[] {
  const steps: StepId[] = [];
  if (manifest.modes.length > 1) steps.push("mode");
  steps.push("permissions");
  if (mode === "configurable" && manifest.required_connections.length > 0)
    steps.push("connections");
  if (mode === "configurable") steps.push("settings");
  if (hasPolicyStep(manifest)) steps.push("policy");
  steps.push("review");
  return steps;
}

/** Connections step: status of each required connector and an inline "Add Stripe test key". */
function ConnectionsStep({
  required,
  onBack,
  onNext,
}: {
  required: string[];
  onBack: () => void;
  onNext: () => void;
}) {
  const connections = useConnections();
  const active = activeConnectors(connections.data?.items);
  const missing = required.filter((c) => !active.has(c));
  return (
    <div>
      <h2 className="mb-1 text-lg font-semibold">Connections</h2>
      <p className="mb-3 text-sm text-gray-800">
        In configurable mode the agent works with your own accounts.
      </p>
      <ErrorBanner error={connections.error} />
      {connections.isPending ? (
        <Spinner label="Checking your connections…" />
      ) : (
        <ul className="mb-4 space-y-2" aria-label="Required connections">
          {required.map((connector) => {
            const conn = connections.data?.items.find(
              (c) => c.connector === connector && c.status === "active",
            );
            return (
              <li
                key={connector}
                className="flex flex-wrap items-center gap-2 rounded-md border border-gray-200 p-3 text-sm"
              >
                <span className="font-medium">{humanize(connector)}</span>
                {conn ? (
                  <>
                    <Badge tone="green">Connected</Badge>
                    <span className="text-gray-700">
                      {conn.label} · <span className="font-mono">{conn.key_hint}</span>
                    </span>
                  </>
                ) : (
                  <Badge tone="amber">Not connected</Badge>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {missing.includes("stripe") && (
        <div className="rounded-md border border-gray-200 p-3">
          <h3 className="mb-2 font-semibold">Add Stripe test key</h3>
          <AddConnectionForm onAdded={() => void connections.refetch()} />
        </div>
      )}
      {!connections.isPending && missing.length > 0 && (
        <p className="mt-3 text-sm text-amber-900">
          Connect {missing.map(humanize).join(", ")} to continue.
        </p>
      )}
      <div className="mt-6 flex justify-between">
        <Button onClick={onBack}>Back</Button>
        <Button
          variant="primary"
          onClick={onNext}
          disabled={connections.isPending || missing.length > 0}
        >
          Next
        </Button>
      </div>
    </div>
  );
}

function Wizard({ agent }: { agent: AgentDetail }) {
  const modes = agent.manifest.modes;
  const [mode, setMode] = useState<DeliveryMode>(modes[0] ?? "ready_to_use");
  const [stepIndex, setStepIndex] = useState(0);
  const [allowed, setAllowed] = useState(false);
  const [config, setConfig] = useState<JsonObject | undefined>(undefined);
  const [policyForm, setPolicyForm] = useState<PolicyForm>(() =>
    policyToForm(agent.manifest.default_policy),
  );
  const [policyErrors, setPolicyErrors] = useState<Record<string, string>>({});
  const install = useCreateInstallation();
  const tools = useTools();
  const navigate = useNavigate();
  const toast = useToast();

  const steps = wizardSteps(agent.manifest, mode);
  const step = steps[Math.min(stepIndex, steps.length - 1)]!;
  const capabilities = agent.manifest.permissions.map((p) => p.capability);
  const toolNames = toolNamesFromCapabilities(capabilities);
  const policyTools = sideEffectTools(toolNames, tools.data);
  const floorTools = floorToolsIn(toolNames);
  const withPolicy = steps.includes("policy");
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
        ...(withPolicy ? { policy: formToPolicy(policyForm) } : {}),
      },
      {
        onSuccess: (inst) => {
          toast("Installed");
          navigate(`/installations/${inst.id}`);
        },
        onError: (error) => {
          if (isApiError(error, "CONFIG_INVALID") && mode === "configurable") go("settings");
          if (isApiError(error, "POLICY_INVALID") && withPolicy) {
            setPolicyErrors(policyErrorsFromPaths(error.fieldErrors));
            go("policy");
          }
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

        {step === "connections" && (
          <ConnectionsStep
            required={agent.manifest.required_connections}
            onBack={back}
            onNext={next}
          />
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

        {step === "policy" && (
          <div>
            <h2 className="mb-1 text-lg font-semibold">Policy</h2>
            <p className="mb-4 text-sm text-gray-800">
              Limits and approvals the platform enforces on every action, whatever the agent
              decides. Prefilled with the agent&apos;s recommended policy.
            </p>
            {tools.isPending ? (
              <Spinner />
            ) : (
              <PolicyEditor
                value={policyForm}
                onChange={(form) => {
                  setPolicyForm(form);
                  setPolicyErrors({});
                }}
                tools={policyTools}
                floorTools={floorTools}
                errors={policyErrors}
              />
            )}
            <div className="mt-6 flex justify-between">
              <Button onClick={back}>Back</Button>
              <Button
                variant="primary"
                onClick={() => {
                  const errors = validatePolicyForm(policyForm);
                  setPolicyErrors(errors);
                  if (Object.keys(errors).length === 0) next();
                }}
              >
                Next
              </Button>
            </div>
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
              {withPolicy && (
                <>
                  <dt className="font-medium text-gray-700">Policy</dt>
                  <dd>
                    <ul className="list-disc pl-5">
                      {policyRuleTexts(formToPolicy(policyForm), floorTools).map((line, i) => (
                        <li key={i}>{line}</li>
                      ))}
                    </ul>
                    {policyRuleTexts(formToPolicy(policyForm), floorTools).length === 0 &&
                      "No limits"}
                  </dd>
                </>
              )}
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
