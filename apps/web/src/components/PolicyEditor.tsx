import { useId, useMemo, type ReactNode } from "react";

import type { ToolDescriptorView } from "../api/types";
import {
  OP_LABELS,
  TOOL_FACTS,
  WEEKDAYS,
  emptyRule,
  factLabel,
  formToPolicy,
  isCentsFact,
  policyRuleTexts,
  timezoneOptions,
  type FactOp,
  type PolicyForm,
  type RuleForm,
} from "../lib/policy";
import { Button, inputClass } from "./ui";

export interface PolicyTool {
  name: string;
  title: string;
}

/** Side-effect tools among `toolNames`, titled from `/tools` (unknown tools keep their name). */
export function sideEffectTools(
  toolNames: string[],
  catalog: Record<string, ToolDescriptorView> | undefined,
): PolicyTool[] {
  return toolNames
    .filter((name) => catalog?.[name]?.side_effect ?? name in TOOL_FACTS)
    .map((name) => ({ name, title: catalog?.[name]?.title ?? name }));
}

function FieldError({ id, error }: { id: string; error?: string }) {
  if (!error) return null;
  return (
    <p id={id} className="mt-1 text-sm text-red-800">
      {error}
    </p>
  );
}

function Labelled({
  id,
  label,
  error,
  help,
  children,
}: {
  id: string;
  label: string;
  error?: string;
  help?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-sm font-medium text-gray-900">
        {label}
      </label>
      {children}
      {help && (
        <p id={`${id}-help`} className="mt-1 text-xs text-gray-700">
          {help}
        </p>
      )}
      <FieldError id={`${id}-error`} error={error} />
    </div>
  );
}

function describedBy(id: string, error?: string, help?: boolean): string | undefined {
  return (
    [error ? `${id}-error` : null, help ? `${id}-help` : null].filter(Boolean).join(" ") ||
    undefined
  );
}

function LockIcon() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 20 20"
      className="size-4 shrink-0 text-gray-700"
      fill="currentColor"
    >
      <path
        fillRule="evenodd"
        d="M10 1a4.5 4.5 0 0 0-4.5 4.5V9H5a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-6a2 2 0 0 0-2-2h-.5V5.5A4.5 4.5 0 0 0 10 1Zm3 8V5.5a3 3 0 1 0-6 0V9h6Z"
        clipRule="evenodd"
      />
    </svg>
  );
}

function RuleEditor({
  index,
  rule,
  tools,
  errors,
  onChange,
  onRemove,
}: {
  index: number;
  rule: RuleForm;
  tools: PolicyTool[];
  errors: Record<string, string>;
  onChange: (rule: RuleForm) => void;
  onRemove: () => void;
}) {
  const id = useId();
  const facts = TOOL_FACTS[rule.tool] ?? [];
  const toolTitle = tools.find((t) => t.name === rule.tool)?.title ?? rule.tool;
  const err = (field: string) => errors[`rules.${index}.${field}`];
  const valueLabel = rule.fact ? factLabel(rule.fact) : "Value";
  return (
    <li className="rounded-md border border-gray-200 p-3">
      <fieldset>
        <legend className="mb-2 text-sm font-semibold text-gray-950">
          Rule {index + 1}: {toolTitle}
        </legend>
        <div className="grid gap-3 sm:grid-cols-2">
          <Labelled id={`${id}-tool`} label="Tool" error={err("tool")}>
            <select
              id={`${id}-tool`}
              className={inputClass}
              value={rule.tool}
              aria-invalid={err("tool") ? true : undefined}
              aria-describedby={describedBy(`${id}-tool`, err("tool"))}
              onChange={(e) => onChange(emptyRule(e.target.value))}
            >
              {!tools.some((t) => t.name === rule.tool) && (
                <option value={rule.tool}>{rule.tool}</option>
              )}
              {tools.map((t) => (
                <option key={t.name} value={t.name}>
                  {t.title}
                </option>
              ))}
            </select>
          </Labelled>
          <fieldset>
            <legend className="mb-1 block text-sm font-medium text-gray-900">When to ask</legend>
            <div className="flex flex-wrap gap-4 pt-1.5 text-sm">
              <label className="inline-flex items-center gap-2">
                <input
                  type="radio"
                  name={`${id}-kind`}
                  checked={rule.kind === "always"}
                  onChange={() => onChange({ ...rule, kind: "always" })}
                />
                Always ask
              </label>
              <label className="inline-flex items-center gap-2">
                <input
                  type="radio"
                  name={`${id}-kind`}
                  checked={rule.kind === "when"}
                  disabled={facts.length === 0}
                  onChange={() =>
                    onChange({ ...rule, kind: "when", fact: rule.fact || facts[0] || "" })
                  }
                />
                Ask when…
              </label>
            </div>
          </fieldset>
        </div>
        {rule.kind === "when" && (
          <div className="mt-3 grid gap-3 sm:grid-cols-3">
            <Labelled id={`${id}-fact`} label="Fact" error={err("fact")}>
              <select
                id={`${id}-fact`}
                className={inputClass}
                value={rule.fact}
                aria-invalid={err("fact") ? true : undefined}
                aria-describedby={describedBy(`${id}-fact`, err("fact"))}
                onChange={(e) => onChange({ ...rule, fact: e.target.value, value: "" })}
              >
                {!facts.includes(rule.fact) && <option value={rule.fact}>{rule.fact}</option>}
                {facts.map((f) => (
                  <option key={f} value={f}>
                    {factLabel(f)}
                  </option>
                ))}
              </select>
            </Labelled>
            <Labelled id={`${id}-op`} label="Condition">
              <select
                id={`${id}-op`}
                className={inputClass}
                value={rule.op}
                onChange={(e) => onChange({ ...rule, op: e.target.value as FactOp })}
              >
                {(Object.keys(OP_LABELS) as FactOp[]).map((op) => (
                  <option key={op} value={op}>
                    {OP_LABELS[op]}
                  </option>
                ))}
              </select>
            </Labelled>
            <Labelled id={`${id}-value`} label={valueLabel} error={err("value")}>
              <input
                id={`${id}-value`}
                className={inputClass}
                inputMode="decimal"
                value={rule.value}
                placeholder={isCentsFact(rule.fact) ? "50.00" : "10"}
                aria-invalid={err("value") ? true : undefined}
                aria-describedby={describedBy(`${id}-value`, err("value"))}
                onChange={(e) => onChange({ ...rule, value: e.target.value })}
              />
            </Labelled>
          </div>
        )}
        <div className="mt-3 text-right">
          <Button variant="ghost" onClick={onRemove}>
            Remove rule {index + 1}
          </Button>
        </div>
      </fieldset>
    </li>
  );
}

/**
 * Policy editor (docs/plan/08 §3.8): timezone, daily spend cap (dollars), max actions per day,
 * working hours, approval rules and blocked tools, with the platform floor rules (read-only,
 * lock icon) and a live preview of the human-readable rules. Controlled: the caller owns the
 * `PolicyForm` and converts it with `formToPolicy` on save.
 */
export function PolicyEditor({
  value,
  onChange,
  tools,
  floorTools = [],
  errors = {},
}: {
  value: PolicyForm;
  onChange: (form: PolicyForm) => void;
  /** The installation's side-effect tools. */
  tools: PolicyTool[];
  /** Platform always-ask tools in scope (floor rules). */
  floorTools?: string[];
  errors?: Record<string, string>;
}) {
  const id = useId();
  const zones = useMemo(() => timezoneOptions([value.timezone]), [value.timezone]);
  const preview = policyRuleTexts(formToPolicy(value), floorTools);
  const set = (patch: Partial<PolicyForm>) => onChange({ ...value, ...patch });
  const setRule = (i: number, rule: RuleForm) =>
    set({ rules: value.rules.map((r, j) => (j === i ? rule : r)) });

  return (
    <div className="space-y-6">
      {errors._form && (
        <p role="alert" className="text-sm text-red-800">
          {errors._form}
        </p>
      )}
      <div className="grid gap-4 sm:grid-cols-3">
        <Labelled id={`${id}-tz`} label="Timezone" error={errors.timezone}>
          <select
            id={`${id}-tz`}
            className={inputClass}
            value={value.timezone}
            onChange={(e) => set({ timezone: e.target.value })}
            aria-invalid={errors.timezone ? true : undefined}
            aria-describedby={describedBy(`${id}-tz`, errors.timezone)}
          >
            {zones.map((z) => (
              <option key={z} value={z}>
                {z}
              </option>
            ))}
          </select>
        </Labelled>
        <Labelled
          id={`${id}-cap`}
          label="Daily spend cap ($)"
          error={errors.spendCap}
          help="Leave empty for no cap."
        >
          <input
            id={`${id}-cap`}
            className={inputClass}
            inputMode="decimal"
            placeholder="No cap"
            value={value.spendCap}
            onChange={(e) => set({ spendCap: e.target.value })}
            aria-invalid={errors.spendCap ? true : undefined}
            aria-describedby={describedBy(`${id}-cap`, errors.spendCap, true)}
          />
        </Labelled>
        <Labelled
          id={`${id}-max`}
          label="Max actions per day"
          error={errors.maxActions}
          help="Actions that change data. Empty means no limit."
        >
          <input
            id={`${id}-max`}
            className={inputClass}
            inputMode="numeric"
            placeholder="No limit"
            value={value.maxActions}
            onChange={(e) => set({ maxActions: e.target.value })}
            aria-invalid={errors.maxActions ? true : undefined}
            aria-describedby={describedBy(`${id}-max`, errors.maxActions, true)}
          />
        </Labelled>
      </div>

      <fieldset className="rounded-md border border-gray-200 p-3">
        <legend className="px-1 text-sm font-semibold text-gray-950">Working hours</legend>
        <label className="inline-flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={value.workingHoursEnabled}
            onChange={(e) => set({ workingHoursEnabled: e.target.checked })}
          />
          Only take actions during working hours
        </label>
        {value.workingHoursEnabled && (
          <div className="mt-3 space-y-3">
            <fieldset aria-describedby={errors.days ? `${id}-days-error` : undefined}>
              <legend className="mb-1 text-sm font-medium text-gray-900">Days</legend>
              <div className="flex flex-wrap gap-3 text-sm">
                {WEEKDAYS.map((d) => (
                  <label key={d.day} className="inline-flex items-center gap-1.5">
                    <input
                      type="checkbox"
                      checked={value.days.includes(d.day)}
                      onChange={(e) =>
                        set({
                          days: e.target.checked
                            ? [...value.days, d.day].sort((a, b) => a - b)
                            : value.days.filter((x) => x !== d.day),
                        })
                      }
                    />
                    <abbr title={d.long} className="no-underline">
                      {d.short}
                    </abbr>
                  </label>
                ))}
              </div>
              <FieldError id={`${id}-days-error`} error={errors.days} />
            </fieldset>
            <div className="grid max-w-md grid-cols-2 gap-3">
              <Labelled id={`${id}-start`} label="Start" error={errors.start}>
                <input
                  id={`${id}-start`}
                  type="time"
                  className={inputClass}
                  value={value.start}
                  onChange={(e) => set({ start: e.target.value })}
                  aria-invalid={errors.start ? true : undefined}
                  aria-describedby={describedBy(`${id}-start`, errors.start)}
                />
              </Labelled>
              <Labelled id={`${id}-end`} label="End" error={errors.end}>
                <input
                  id={`${id}-end`}
                  type="time"
                  className={inputClass}
                  value={value.end}
                  onChange={(e) => set({ end: e.target.value })}
                  aria-invalid={errors.end ? true : undefined}
                  aria-describedby={describedBy(`${id}-end`, errors.end)}
                />
              </Labelled>
            </div>
          </div>
        )}
      </fieldset>

      <section aria-labelledby={`${id}-rules`}>
        <h3 id={`${id}-rules`} className="mb-2 text-sm font-semibold text-gray-950">
          Approval rules
        </h3>
        {floorTools.length > 0 && (
          <ul aria-label="Platform rules" className="mb-3 space-y-1">
            {floorTools.map((t) => (
              <li
                key={t}
                className="flex items-center gap-2 rounded-md bg-gray-100 px-3 py-2 text-sm text-gray-900"
              >
                <LockIcon />
                <span>
                  Always ask me before {t}{" "}
                  <span className="text-gray-700">(platform rule, cannot be changed)</span>
                </span>
              </li>
            ))}
          </ul>
        )}
        {value.rules.length === 0 ? (
          <p className="mb-3 text-sm text-gray-800">
            No approval rules: actions run without asking (within the limits above).
          </p>
        ) : (
          <ol className="mb-3 space-y-3">
            {value.rules.map((rule, i) => (
              <RuleEditor
                key={i}
                index={i}
                rule={rule}
                tools={tools}
                errors={errors}
                onChange={(r) => setRule(i, r)}
                onRemove={() => set({ rules: value.rules.filter((_, j) => j !== i) })}
              />
            ))}
          </ol>
        )}
        <FieldError id={`${id}-rules-error`} error={errors.rules} />
        <Button
          onClick={() => set({ rules: [...value.rules, emptyRule(tools[0]!.name)] })}
          disabled={tools.length === 0 || value.rules.length >= 20}
        >
          Add rule
        </Button>
        {tools.length === 0 && (
          <p className="mt-2 text-sm text-gray-700">This agent has no actions that change data.</p>
        )}
      </section>

      {tools.length > 0 && (
        <fieldset aria-describedby={errors.blockedTools ? `${id}-blocked-error` : undefined}>
          <legend className="mb-1 text-sm font-semibold text-gray-950">Blocked tools</legend>
          <p className="mb-2 text-xs text-gray-700">The agent is never allowed to use these.</p>
          <div className="flex flex-col gap-1.5 text-sm">
            {tools.map((t) => (
              <label key={t.name} className="inline-flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={value.blockedTools.includes(t.name)}
                  onChange={(e) =>
                    set({
                      blockedTools: e.target.checked
                        ? [...value.blockedTools, t.name]
                        : value.blockedTools.filter((x) => x !== t.name),
                    })
                  }
                />
                {t.title} <span className="font-mono text-xs text-gray-700">{t.name}</span>
              </label>
            ))}
          </div>
          <FieldError id={`${id}-blocked-error`} error={errors.blockedTools} />
        </fieldset>
      )}

      <section aria-labelledby={`${id}-preview`} className="rounded-md bg-blue-50 p-3">
        <h3 id={`${id}-preview`} className="mb-1 text-sm font-semibold text-blue-950">
          Rules preview
        </h3>
        {preview.length === 0 ? (
          <p className="text-sm text-blue-950">No rules: the agent acts without limits.</p>
        ) : (
          <ul
            className="list-disc space-y-0.5 pl-5 text-sm text-blue-950"
            data-testid="policy-preview"
          >
            {preview.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
