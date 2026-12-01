import { useId, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";

import { fieldErrorMap, isApiError } from "../api/errors";
import type { Installation, KnowledgeDocument, Schedule, WebhookCreated } from "../api/types";
import { ErrorBanner } from "../components/ErrorBanner";
import { TextField } from "../components/Field";
import { Modal } from "../components/Modal";
import { PolicyEditor, sideEffectTools } from "../components/PolicyEditor";
import { useToast } from "../components/Toast";
import { Badge, Button, Card, EmptyState, Spinner, inputClass, type Tone } from "../components/ui";
import {
  useCreateSchedule,
  useCreateWebhook,
  useDeleteDocument,
  useDeleteSchedule,
  useDeleteWebhook,
  useDocuments,
  useSchedules,
  useUpdateSchedule,
  useUploadDocument,
  useWebhooks,
} from "../features/automation/hooks";
import { useAgent, useTools } from "../features/catalog/hooks";
import {
  usePatchInstallation,
  usePolicy,
  usePutPolicy,
  useSetPaused,
  useSpendToday,
} from "../features/installations/hooks";
import { formatCents, formatDateTime, formatNumber, humanize } from "../lib/format";
import {
  browserTimezone,
  floorToolsIn,
  formToPolicy,
  policyErrorsFromPaths,
  policyToForm,
  timezoneOptions,
  toolNamesFromCapabilities,
  validatePolicyForm,
  type PolicyForm,
} from "../lib/policy";

const th = "px-3 py-2";

/* ------------------------------------------------------------------ Overview (P2 parts) */

/** "Spend today" (08 §3.4 Overview, P2). */
export function SpendTodayCard({ inst }: { inst: Installation }) {
  const spend = useSpendToday(inst.id);
  return (
    <Card aria-labelledby="spend-heading">
      <h2 id="spend-heading" className="mb-2 text-lg font-semibold">
        Spend today
      </h2>
      <ErrorBanner error={spend.error} />
      {spend.isPending ? (
        <Spinner />
      ) : spend.data ? (
        <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-3">
          <div>
            <dt className="text-gray-700">Money moved</dt>
            <dd className="text-lg font-semibold">
              {formatCents(spend.data.spent_cents)}
              <span className="text-sm font-normal text-gray-700">
                {" "}
                / {spend.data.cap_cents === null ? "no cap" : formatCents(spend.data.cap_cents)}
              </span>
            </dd>
          </div>
          <div>
            <dt className="text-gray-700">Actions</dt>
            <dd className="text-lg font-semibold">
              {formatNumber(spend.data.side_effects_count)}
              <span className="text-sm font-normal text-gray-700">
                {" "}
                /{" "}
                {spend.data.max_side_effects === null
                  ? "no limit"
                  : formatNumber(spend.data.max_side_effects)}
              </span>
            </dd>
          </div>
          <div>
            <dt className="text-gray-700">Day</dt>
            <dd>
              {spend.data.date} <span className="text-gray-700">({spend.data.timezone})</span>
            </dd>
          </div>
        </dl>
      ) : null}
    </Card>
  );
}

export const PAUSE_WARNING =
  "Pausing cancels running runs and blocks all actions within 5 seconds.";

/** Pause/Resume with a confirm dialog (08 §3.4 Overview, P2). */
export function PauseButton({ inst }: { inst: Installation }) {
  const [confirming, setConfirming] = useState(false);
  const setPaused = useSetPaused(inst.id);
  const toast = useToast();
  if (!inst.enabled) {
    return (
      <>
        <Button
          key="resume"
          variant="primary"
          disabled={setPaused.isPending}
          onClick={() => setPaused.mutate(false, { onSuccess: () => toast("Resumed") })}
        >
          {setPaused.isPending ? "Resuming…" : "Resume"}
        </Button>
        <ErrorBanner error={setPaused.error} />
      </>
    );
  }
  return (
    <>
      <Button
        key="pause"
        onClick={() => {
          setPaused.reset();
          setConfirming(true);
        }}
      >
        Pause
      </Button>
      {confirming && (
        <Modal title={`Pause ${inst.agent.name}?`} onClose={() => setConfirming(false)}>
          <p className="text-sm text-gray-800">{PAUSE_WARNING}</p>
          <p className="mt-2 text-sm text-gray-800">
            Schedules and webhooks do not start runs while it is paused. You can resume at any time.
          </p>
          <ErrorBanner error={setPaused.error} />
          <div className="mt-4 flex justify-end gap-2">
            <Button onClick={() => setConfirming(false)}>Keep running</Button>
            <Button
              variant="danger"
              disabled={setPaused.isPending}
              onClick={() =>
                setPaused.mutate(true, {
                  onSuccess: () => {
                    setConfirming(false);
                    toast("Paused");
                  },
                })
              }
            >
              {setPaused.isPending ? "Pausing…" : "Pause"}
            </Button>
          </div>
        </Modal>
      )}
    </>
  );
}

/* ------------------------------------------------------------------ Settings: version */

/** New approved permissions after an upgrade: the current ones minus `extra` plus `missing`. */
export function upgradedPermissions(current: string[], missing: string[], extra: string[]) {
  return [...new Set([...current.filter((c) => !extra.includes(c)), ...missing])].sort();
}

function asStrings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

/**
 * Upgrade/rollback select (08 §3.4 Settings, P2). The control API answers a version change that
 * needs different permissions with `PERMISSIONS_NOT_APPROVED` and the diff (`missing`/`extra`);
 * the diff is shown and the change is re-sent with the re-approved permissions.
 */
export function VersionCard({ inst }: { inst: Installation }) {
  const agent = useAgent(inst.agent.slug);
  const patch = usePatchInstallation(inst.id);
  const toast = useToast();
  const id = useId();
  const [target, setTarget] = useState(inst.upgrade_available?.version_id ?? inst.version.id);
  const [approved, setApproved] = useState(false);
  const diff = isApiError(patch.error, "PERMISSIONS_NOT_APPROVED")
    ? {
        missing: asStrings(patch.error.details.missing),
        extra: asStrings(patch.error.details.extra),
      }
    : null;
  const titles = Object.fromEntries(
    (agent.data?.manifest.permissions ?? []).map((p) => [p.capability, p.title]),
  );
  const versions = agent.data?.versions ?? [];
  const targetLabel = versions.find((v) => v.id === target)?.version;

  function change() {
    patch.mutate(
      diff
        ? {
            version_id: target,
            approved_permissions: upgradedPermissions(
              inst.approved_permissions,
              diff.missing,
              diff.extra,
            ),
          }
        : { version_id: target },
      {
        onSuccess: (updated) => {
          setApproved(false);
          toast(`Now on version ${updated.version.version}`);
        },
      },
    );
  }

  return (
    <Card aria-labelledby={`${id}-heading`}>
      <h2 id={`${id}-heading`} className="mb-1 text-lg font-semibold">
        Version
      </h2>
      <p className="mb-3 text-sm text-gray-800">
        Installed: v{inst.version.version}
        {inst.upgrade_available && (
          <>
            {" "}
            · <Badge tone="blue">v{inst.upgrade_available.version} available</Badge>
          </>
        )}
      </p>
      <ErrorBanner error={agent.error} />
      {agent.isPending ? (
        <Spinner />
      ) : versions.length > 0 ? (
        <div className="flex flex-wrap items-end gap-2">
          <div>
            <label htmlFor={`${id}-select`} className="mb-1 block text-sm font-medium">
              Upgrade or roll back to
            </label>
            <select
              id={`${id}-select`}
              className={inputClass}
              value={target}
              onChange={(e) => {
                setTarget(e.target.value);
                setApproved(false);
                patch.reset();
              }}
            >
              {versions.map((v) => (
                <option key={v.id} value={v.id}>
                  v{v.version}
                  {v.id === inst.version.id ? " (installed)" : ""}
                </option>
              ))}
            </select>
          </div>
          <Button
            variant="primary"
            onClick={change}
            disabled={target === inst.version.id || patch.isPending || (!!diff && !approved)}
          >
            {patch.isPending ? "Changing…" : "Change version"}
          </Button>
        </div>
      ) : null}
      {diff ? (
        <div className="mt-4 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
          <p className="font-semibold">v{targetLabel} needs different permissions</p>
          {diff.missing.length > 0 && (
            <>
              <p className="mt-2">New permissions:</p>
              <ul className="list-disc pl-5">
                {diff.missing.map((c) => (
                  <li key={c}>
                    {titles[c] && `${titles[c]} `}
                    <span className="font-mono text-xs">{c}</span>
                  </li>
                ))}
              </ul>
            </>
          )}
          {diff.extra.length > 0 && (
            <>
              <p className="mt-2">No longer needed:</p>
              <ul className="list-disc pl-5">
                {diff.extra.map((c) => (
                  <li key={c} className="font-mono text-xs">
                    {c}
                  </li>
                ))}
              </ul>
            </>
          )}
          <label className="mt-3 flex items-start gap-2 font-medium">
            <input
              type="checkbox"
              checked={approved}
              onChange={(e) => setApproved(e.target.checked)}
              className="mt-0.5"
            />
            I allow {inst.agent.name} v{targetLabel} to do this on my behalf.
          </label>
        </div>
      ) : (
        <ErrorBanner error={patch.error} />
      )}
    </Card>
  );
}

/* ------------------------------------------------------------------ Policy tab */

const FLOOR_RULE = /^Always ask me before (\S+) \(platform rule\)$/;

function PolicyTabForm({
  inst,
  initial,
  effectiveRules,
}: {
  inst: Installation;
  initial: PolicyForm;
  effectiveRules: string[];
}) {
  const [form, setForm] = useState(initial);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const tools = useTools();
  const save = usePutPolicy(inst.id);
  const toast = useToast();
  const toolNames = toolNamesFromCapabilities(inst.approved_permissions);
  const fromServer = effectiveRules
    .map((line) => FLOOR_RULE.exec(line)?.[1])
    .filter((t): t is string => !!t);
  const floorTools = fromServer.length > 0 ? fromServer : floorToolsIn(toolNames);

  function submit(event: FormEvent) {
    event.preventDefault();
    const found = validatePolicyForm(form);
    setErrors(found);
    if (Object.keys(found).length > 0) return;
    save.mutate(formToPolicy(form), {
      onSuccess: () => toast("Policy saved"),
      onError: (error) => {
        if (isApiError(error, "POLICY_INVALID"))
          setErrors(policyErrorsFromPaths(error.fieldErrors));
      },
    });
  }

  if (tools.isPending) return <Spinner />;
  return (
    <form onSubmit={submit} noValidate aria-label="Policy">
      <PolicyEditor
        value={form}
        onChange={(f) => {
          setForm(f);
          setErrors({});
        }}
        tools={sideEffectTools(toolNames, tools.data)}
        floorTools={floorTools}
        errors={errors}
      />
      {!isApiError(save.error, "POLICY_INVALID") && <ErrorBanner error={save.error} />}
      {Object.keys(errors).length > 0 && (
        <p role="alert" className="mt-4 text-sm text-red-800">
          Fix the highlighted fields before saving.
        </p>
      )}
      <div className="mt-4">
        <Button type="submit" variant="primary" disabled={save.isPending}>
          {save.isPending ? "Saving…" : "Save policy"}
        </Button>
      </div>
    </form>
  );
}

/** Policy tab (08 §3.4, P2): the editor with Save → `PUT .../policy`, plus `effective_rules`. */
export function PolicyTab({ inst }: { inst: Installation }) {
  const policy = usePolicy(inst.id);
  if (policy.isPending) return <Spinner />;
  if (policy.isError) return <ErrorBanner error={policy.error} title="Could not load the policy" />;
  const { effective_rules } = policy.data;
  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_300px]">
      <Card aria-labelledby="policy-edit-heading">
        <h2 id="policy-edit-heading" className="mb-1 text-lg font-semibold">
          Policy
        </h2>
        <p className="mb-4 text-sm text-gray-800">
          The platform enforces these limits and approvals on every action, whatever the agent
          decides.
        </p>
        <PolicyTabForm
          key={policy.dataUpdatedAt}
          inst={inst}
          initial={policyToForm(policy.data.policy)}
          effectiveRules={effective_rules}
        />
      </Card>
      <Card aria-labelledby="policy-effective-heading" className="self-start">
        <h2 id="policy-effective-heading" className="mb-2 text-lg font-semibold">
          Effective rules
        </h2>
        <p className="mb-2 text-xs text-gray-700">As saved and enforced now.</p>
        {effective_rules.length === 0 ? (
          <p className="text-sm text-gray-800">No rules.</p>
        ) : (
          <ul className="list-disc space-y-1 pl-5 text-sm" data-testid="effective-rules">
            {effective_rules.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ Schedules tab */

export const SCHEDULE_PRESETS = [
  { id: "hourly", label: "Hourly", cron: "0 * * * *" },
  { id: "daily", label: "Daily at 9:00", cron: "0 9 * * *" },
  { id: "weekdays", label: "Weekdays at 9:00", cron: "0 9 * * 1-5" },
  { id: "custom", label: "Custom cron", cron: "" },
] as const;

export function describeCron(cron: string): string {
  return SCHEDULE_PRESETS.find((p) => p.cron && p.cron === cron)?.label ?? cron;
}

/** Shown on the trigger tabs when the agent's manifest lacks the trigger. */
function useSupportsTrigger(inst: Installation, trigger: string): boolean | null {
  const agent = useAgent(inst.agent.slug);
  if (agent.isPending) return null;
  // Internal agents are not in the catalog: let the API decide.
  if (agent.isError) return true;
  return agent.data.manifest.triggers.includes(trigger);
}

function Switch({
  checked,
  onChange,
  label,
  disabled,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <label className="inline-flex cursor-pointer items-center gap-2 text-sm">
      <input
        type="checkbox"
        role="switch"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
        className="peer sr-only"
      />
      <span
        aria-hidden="true"
        className="relative h-5 w-9 rounded-full bg-gray-400 transition-colors peer-checked:bg-green-700 peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-blue-700 after:absolute after:top-0.5 after:left-0.5 after:size-4 after:rounded-full after:bg-white after:transition-transform peer-checked:after:translate-x-4"
      />
      <span>{checked ? "Enabled" : "Disabled"}</span> <span className="sr-only">{label}</span>
    </label>
  );
}

function AddScheduleForm({ inst }: { inst: Installation }) {
  const id = useId();
  const [preset, setPreset] = useState<string>("hourly");
  const [custom, setCustom] = useState("");
  const [timezone, setTimezone] = useState(browserTimezone);
  const [enabled, setEnabled] = useState(true);
  const create = useCreateSchedule(inst.id);
  const toast = useToast();
  const fields = fieldErrorMap(create.error);
  const cron =
    preset === "custom" ? custom.trim() : SCHEDULE_PRESETS.find((p) => p.id === preset)!.cron;

  function submit(event: FormEvent) {
    event.preventDefault();
    create.mutate(
      { cron, timezone, enabled },
      {
        onSuccess: () => {
          toast("Schedule added");
          setCustom("");
        },
      },
    );
  }

  return (
    <form onSubmit={submit} noValidate aria-label="Add schedule">
      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label htmlFor={`${id}-preset`} className="mb-1 block text-sm font-medium">
            Repeat
          </label>
          <select
            id={`${id}-preset`}
            className={inputClass}
            value={preset}
            onChange={(e) => setPreset(e.target.value)}
          >
            {SCHEDULE_PRESETS.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
                {p.cron ? ` (${p.cron})` : ""}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor={`${id}-tz`} className="mb-1 block text-sm font-medium">
            Timezone
          </label>
          <select
            id={`${id}-tz`}
            className={inputClass}
            value={timezone}
            onChange={(e) => setTimezone(e.target.value)}
            aria-invalid={fields.timezone ? true : undefined}
            aria-describedby={fields.timezone ? `${id}-tz-error` : undefined}
          >
            {timezoneOptions([timezone]).map((z) => (
              <option key={z} value={z}>
                {z}
              </option>
            ))}
          </select>
          {fields.timezone && (
            <p id={`${id}-tz-error`} className="mt-1 text-sm text-red-800">
              {fields.timezone}
            </p>
          )}
        </div>
      </div>
      {preset === "custom" && (
        <div className="mt-3">
          <TextField
            label="Cron expression"
            value={custom}
            onChange={(e) => setCustom(e.target.value)}
            placeholder="*/30 * * * *"
            className={`${inputClass} font-mono`}
            help="Five fields: minute hour day-of-month month day-of-week. At least 5 minutes apart."
            error={fields.cron}
          />
        </div>
      )}
      {preset !== "custom" && fields.cron && (
        <p className="mt-2 text-sm text-red-800">{fields.cron}</p>
      )}
      <label className="mt-3 flex items-center gap-2 text-sm">
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
        Enabled
      </label>
      {!fields.cron && !fields.timezone && <ErrorBanner error={create.error} />}
      <Button type="submit" variant="primary" className="mt-3" disabled={create.isPending || !cron}>
        {create.isPending ? "Adding…" : "Add schedule"}
      </Button>
    </form>
  );
}

function ScheduleRow({ inst, schedule }: { inst: Installation; schedule: Schedule }) {
  const update = useUpdateSchedule(inst.id);
  const remove = useDeleteSchedule(inst.id);
  const name = describeCron(schedule.cron);
  return (
    <tr>
      <td className="px-3 py-2">
        <span className="font-medium">{name}</span>
        {name !== schedule.cron && (
          <span className="ml-2 font-mono text-xs text-gray-700">{schedule.cron}</span>
        )}
      </td>
      <td className="px-3 py-2">{schedule.timezone}</td>
      <td className="px-3 py-2 whitespace-nowrap">{formatDateTime(schedule.next_run_at)}</td>
      <td className="px-3 py-2 whitespace-nowrap">
        {schedule.last_run_id ? (
          <Link to={`/runs/${schedule.last_run_id}`} className="text-blue-800 underline">
            {formatDateTime(schedule.last_run_at)}
          </Link>
        ) : (
          "—"
        )}
      </td>
      <td className="px-3 py-2">
        <Switch
          checked={schedule.enabled}
          disabled={update.isPending}
          onChange={(enabled) => update.mutate({ id: schedule.id, enabled })}
          label={`Schedule ${name}`}
        />
        <ErrorBanner error={update.error ?? remove.error} />
      </td>
      <td className="px-3 py-2 text-right">
        <Button
          variant="ghost"
          disabled={remove.isPending}
          onClick={() => remove.mutate(schedule.id)}
        >
          Delete <span className="sr-only">schedule {name}</span>
        </Button>
      </td>
    </tr>
  );
}

/** Schedules tab (08 §3.4, P2): list, add (presets or custom cron, timezone), toggle, delete. */
export function SchedulesTab({ inst }: { inst: Installation }) {
  const supported = useSupportsTrigger(inst, "schedule");
  const schedules = useSchedules(inst.id);
  if (supported === null) return <Spinner />;
  if (!supported)
    return <EmptyState>{inst.agent.name} cannot be started on a schedule.</EmptyState>;
  const items = schedules.data?.items ?? [];
  return (
    <div className="space-y-6">
      <section aria-labelledby="schedules-heading">
        <h2 id="schedules-heading" className="mb-2 text-lg font-semibold">
          Schedules
        </h2>
        <ErrorBanner error={schedules.error} />
        {schedules.isPending ? (
          <Spinner />
        ) : items.length === 0 ? (
          <EmptyState>No schedules yet.</EmptyState>
        ) : (
          <div className="overflow-x-auto rounded-lg border border-gray-200 bg-white">
            <table className="w-full text-left text-sm">
              <caption className="sr-only">Schedules</caption>
              <thead className="bg-blue-50 text-xs font-semibold text-blue-950">
                <tr>
                  <th scope="col" className={th}>
                    When
                  </th>
                  <th scope="col" className={th}>
                    Timezone
                  </th>
                  <th scope="col" className={th}>
                    Next run
                  </th>
                  <th scope="col" className={th}>
                    Last run
                  </th>
                  <th scope="col" className={th}>
                    Enabled
                  </th>
                  <th scope="col" className={th}>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {items.map((s) => (
                  <ScheduleRow key={s.id} inst={inst} schedule={s} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <Card aria-labelledby="schedule-add-heading">
        <h2 id="schedule-add-heading" className="mb-3 text-lg font-semibold">
          Add a schedule
        </h2>
        <AddScheduleForm inst={inst} />
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ Webhooks tab */

function CopyField({ label, value }: { label: string; value: string }) {
  const id = useId();
  const [copied, setCopied] = useState(false);
  return (
    <div className="mb-3">
      <label htmlFor={id} className="mb-1 block text-sm font-medium">
        {label}
      </label>
      <div className="flex gap-2">
        <input id={id} readOnly value={value} className={`${inputClass} font-mono text-xs`} />
        <Button
          onClick={() => {
            void navigator.clipboard?.writeText(value).then(() => setCopied(true));
          }}
        >
          {copied ? "Copied" : "Copy"} <span className="sr-only">{label}</span>
        </Button>
      </div>
    </div>
  );
}

/** Opens the sandbox UI's tickets tab (where "Simulate a new ticket" lives) in a new tab. */
export function sandboxTicketsUrl(sandboxUrl: string): string {
  try {
    const url = new URL(sandboxUrl, window.location.origin);
    url.searchParams.set("tab", "tickets");
    return url.toString();
  } catch {
    return sandboxUrl;
  }
}

/** Webhooks tab (08 §3.4, P2): create (URL and secret shown once), list, delete, test ticket. */
export function WebhooksTab({ inst }: { inst: Installation }) {
  const supported = useSupportsTrigger(inst, "webhook");
  const webhooks = useWebhooks(inst.id);
  const create = useCreateWebhook(inst.id);
  const remove = useDeleteWebhook(inst.id);
  const [connect, setConnect] = useState(true);
  const [created, setCreated] = useState<WebhookCreated | null>(null);
  if (supported === null) return <Spinner />;
  if (!supported) return <EmptyState>{inst.agent.name} cannot be started by a webhook.</EmptyState>;
  const items = webhooks.data?.items ?? [];

  return (
    <div className="space-y-6">
      <Card aria-labelledby="webhook-add-heading">
        <h2 id="webhook-add-heading" className="mb-2 text-lg font-semibold">
          Create a webhook
        </h2>
        <p className="mb-3 text-sm text-gray-800">
          Each signed request to the webhook URL starts a run with the request body as input.
        </p>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={connect} onChange={(e) => setConnect(e.target.checked)} />
          Connect to sandbox helpdesk (new tickets start a run)
        </label>
        <ErrorBanner error={create.error} />
        <div className="mt-3 flex flex-wrap gap-2">
          <Button
            variant="primary"
            disabled={create.isPending}
            onClick={() => create.mutate(connect, { onSuccess: setCreated })}
          >
            {create.isPending ? "Creating…" : "Create webhook"}
          </Button>
          <a
            href={sandboxTicketsUrl(inst.sandbox_url)}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center rounded-md border border-gray-300 bg-white px-3.5 py-2 text-sm font-medium text-gray-900 hover:bg-gray-50"
          >
            Send a test ticket <span className="sr-only">(opens the sandbox in a new tab)</span>
          </a>
        </div>
      </Card>
      <section aria-labelledby="webhooks-heading">
        <h2 id="webhooks-heading" className="mb-2 text-lg font-semibold">
          Webhooks
        </h2>
        <ErrorBanner error={webhooks.error ?? remove.error} />
        {webhooks.isPending ? (
          <Spinner />
        ) : items.length === 0 ? (
          <EmptyState>No webhooks yet.</EmptyState>
        ) : (
          <div className="overflow-x-auto rounded-lg border border-gray-200 bg-white">
            <table className="w-full text-left text-sm">
              <caption className="sr-only">Webhooks</caption>
              <thead className="bg-blue-50 text-xs font-semibold text-blue-950">
                <tr>
                  <th scope="col" className={th}>
                    URL
                  </th>
                  <th scope="col" className={th}>
                    Status
                  </th>
                  <th scope="col" className={th}>
                    Created
                  </th>
                  <th scope="col" className={th}>
                    Last received
                  </th>
                  <th scope="col" className={th}>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {items.map((w) => (
                  <tr key={w.id}>
                    <td className="px-3 py-2 font-mono text-xs break-all">{w.url}</td>
                    <td className="px-3 py-2">
                      <Badge tone={w.enabled ? "green" : "gray"}>
                        {w.enabled ? "Enabled" : "Disabled"}
                      </Badge>
                    </td>
                    <td className="px-3 py-2 whitespace-nowrap">{formatDateTime(w.created_at)}</td>
                    <td className="px-3 py-2 whitespace-nowrap">
                      {formatDateTime(w.last_received_at)}
                    </td>
                    <td className="px-3 py-2 text-right">
                      <Button
                        variant="ghost"
                        disabled={remove.isPending}
                        onClick={() => remove.mutate(w.id)}
                      >
                        Delete <span className="sr-only">webhook {w.url}</span>
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {created && (
        <Modal title="Your new webhook" onClose={() => setCreated(null)}>
          <p className="mb-3 text-sm text-gray-800">
            Copy the secret now: it is shown only once. Sign each request body with HMAC-SHA256 and
            send it as <code className="font-mono">X-AM-Signature: sha256=&lt;hex&gt;</code>.
          </p>
          <CopyField label="Webhook URL" value={created.url} />
          <CopyField label="Signing secret" value={created.secret} />
          <div className="mt-4 flex justify-end">
            <Button variant="primary" onClick={() => setCreated(null)}>
              Done
            </Button>
          </div>
        </Modal>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ Knowledge tab */

export const MAX_DOCUMENT_BYTES = 1024 * 1024;

/** Client-side check before upload: `.md`/`.txt`, at most 1 MB (08 §3.4). */
export function documentProblem(file: File): string | null {
  if (!/\.(md|txt)$/i.test(file.name)) return "Only .md and .txt files can be uploaded.";
  if (file.size > MAX_DOCUMENT_BYTES) return "The file is larger than 1 MB.";
  return null;
}

const DOC_TONE: Record<KnowledgeDocument["state"], Tone> = {
  processing: "blue",
  ready: "green",
  failed: "red",
};

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

/** Knowledge tab (08 §3.4, P2): upload (.md/.txt ≤ 1 MB), list with state chips, delete. */
export function KnowledgeTab({ inst }: { inst: Installation }) {
  const id = useId();
  const usesKnowledge = inst.approved_permissions.includes("knowledge:search");
  const documents = useDocuments(inst.id);
  const upload = useUploadDocument(inst.id);
  const remove = useDeleteDocument(inst.id);
  const toast = useToast();
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  if (!usesKnowledge)
    return <EmptyState>{inst.agent.name} does not use a knowledge base.</EmptyState>;
  const items = documents.data?.items ?? [];
  const uploadError = fieldErrorMap(upload.error).file;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!file) return;
    const found = documentProblem(file);
    setProblem(found);
    if (found) return;
    upload.mutate(file, {
      onSuccess: () => {
        toast(`Uploaded ${file.name}`);
        setFile(null);
        if (inputRef.current) inputRef.current.value = "";
      },
    });
  }

  const error = problem ?? uploadError;
  return (
    <div className="space-y-6">
      <Card aria-labelledby="kb-upload-heading">
        <h2 id="kb-upload-heading" className="mb-2 text-lg font-semibold">
          Upload a document
        </h2>
        <form onSubmit={submit} noValidate aria-label="Upload a document">
          <label htmlFor={`${id}-file`} className="mb-1 block text-sm font-medium">
            Document (.md or .txt, up to 1 MB)
          </label>
          <input
            ref={inputRef}
            id={`${id}-file`}
            type="file"
            accept=".md,.txt,text/markdown,text/plain"
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? `${id}-file-error` : undefined}
            onChange={(e) => {
              const f = e.target.files?.[0] ?? null;
              setFile(f);
              setProblem(f ? documentProblem(f) : null);
              upload.reset();
            }}
            className="block text-sm"
          />
          {error && (
            <p id={`${id}-file-error`} className="mt-1 text-sm text-red-800">
              {error}
            </p>
          )}
          {!uploadError && <ErrorBanner error={upload.error} />}
          <Button
            type="submit"
            variant="primary"
            className="mt-3"
            disabled={!file || !!problem || upload.isPending}
          >
            {upload.isPending ? "Uploading…" : "Upload"}
          </Button>
        </form>
      </Card>
      <section aria-labelledby="kb-list-heading">
        <h2 id="kb-list-heading" className="mb-2 text-lg font-semibold">
          Documents
        </h2>
        <ErrorBanner error={documents.error ?? remove.error} />
        {documents.isPending ? (
          <Spinner />
        ) : items.length === 0 ? (
          <EmptyState>No documents yet.</EmptyState>
        ) : (
          <div className="overflow-x-auto rounded-lg border border-gray-200 bg-white">
            <table className="w-full text-left text-sm">
              <caption className="sr-only">Knowledge documents</caption>
              <thead className="bg-blue-50 text-xs font-semibold text-blue-950">
                <tr>
                  <th scope="col" className={th}>
                    File
                  </th>
                  <th scope="col" className={th}>
                    State
                  </th>
                  <th scope="col" className={th}>
                    Size
                  </th>
                  <th scope="col" className={th}>
                    Chunks
                  </th>
                  <th scope="col" className={th}>
                    Uploaded
                  </th>
                  <th scope="col" className={th}>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {items.map((d) => (
                  <tr key={d.id}>
                    <td className="px-3 py-2 font-medium break-all">{d.filename}</td>
                    <td className="px-3 py-2">
                      <Badge tone={DOC_TONE[d.state]}>{humanize(d.state)}</Badge>
                      {d.error && <p className="mt-1 text-xs text-red-800">{d.error}</p>}
                    </td>
                    <td className="px-3 py-2 whitespace-nowrap">{formatBytes(d.size_bytes)}</td>
                    <td className="px-3 py-2">{d.chunk_count}</td>
                    <td className="px-3 py-2 whitespace-nowrap">{formatDateTime(d.created_at)}</td>
                    <td className="px-3 py-2 text-right">
                      <Button
                        variant="ghost"
                        disabled={remove.isPending}
                        onClick={() =>
                          remove.mutate(d.id, { onSuccess: () => toast(`Deleted ${d.filename}`) })
                        }
                      >
                        Delete <span className="sr-only">{d.filename}</span>
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
