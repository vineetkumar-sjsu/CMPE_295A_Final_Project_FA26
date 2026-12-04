import type { ApprovalRule, FactRule, Policy } from "../api/types";

/**
 * Policy editor model (docs/plan/08 §3.8) and its conversions to and from the `Policy` model
 * (docs/plan/05 §7.1). The form keeps what the buyer types (dollars, empty strings) so that
 * editing never loses input; `formToPolicy` produces the exact API object.
 */

export type FactOp = FactRule["op"];

export interface RuleForm {
  tool: string;
  /** "always" → `{tool, always: true}`; "when" → `{tool, fact, op, value}`. */
  kind: "always" | "when";
  fact: string;
  op: FactOp;
  /** In display units: dollars for `*_cents` facts, the raw number otherwise. */
  value: string;
}

export interface PolicyForm {
  timezone: string;
  /** Dollars; empty = no cap. */
  spendCap: string;
  /** Empty = no limit. */
  maxActions: string;
  workingHoursEnabled: boolean;
  /** ISO weekdays, Mon = 1. */
  days: number[];
  start: string;
  end: string;
  rules: RuleForm[];
  blockedTools: string[];
}

export const OP_LABELS: Record<FactOp, string> = {
  gt: "is greater than",
  gte: "is at least",
  lt: "is less than",
  lte: "is at most",
  eq: "is equal to",
};

/** Same wording as the control API's rule text (am_policy `_OP_TEXT`, 05 §7.2). */
const OP_TEXT: Record<FactOp, string> = {
  gt: "greater than",
  gte: "at least",
  lt: "less than",
  lte: "at most",
  eq: "equal to",
};

export const WEEKDAYS: { day: number; short: string; long: string }[] = [
  { day: 1, short: "Mon", long: "Monday" },
  { day: 2, short: "Tue", long: "Tuesday" },
  { day: 3, short: "Wed", long: "Wednesday" },
  { day: 4, short: "Thu", long: "Thursday" },
  { day: 5, short: "Fri", long: "Friday" },
  { day: 6, short: "Sat", long: "Saturday" },
  { day: 7, short: "Sun", long: "Sunday" },
];

const DEFAULT_DAYS = [1, 2, 3, 4, 5];
const DEFAULT_START = "09:00";
const DEFAULT_END = "17:00";

/**
 * WORKAROUND: `GET /tools` (ToolDescriptorView) does not include the catalog's `facts` or
 * `always_requires_approval`, which the editor needs (08 §3.8). These mirror
 * `contracts/tools/tool-catalog.yaml`; tools missing here only get "Always ask".
 */
export const TOOL_FACTS: Record<string, string[]> = {
  "helpdesk.reply_ticket": [],
  "helpdesk.escalate_ticket": [],
  "stripe.create_refund": ["amount_cents"],
  "stripe.update_product_price": [
    "old_unit_amount_cents",
    "new_unit_amount_cents",
    "change_pct",
    "abs_change_pct",
  ],
  "stripe.create_draft_invoice": ["total_cents"],
  "stripe.finalize_invoice": ["total_cents"],
};

/** WORKAROUND: catalog tools with `always_requires_approval` (platform floor rules). */
export const PLATFORM_APPROVAL_TOOLS: string[] = ["stripe.finalize_invoice"];

/** Labels from 08 §3.8; other facts fall back to a readable name. */
export const FACT_LABELS: Record<string, string> = {
  amount_cents: "Amount ($)",
  abs_change_pct: "Price change (%)",
  total_cents: "Invoice total ($)",
  change_pct: "Signed price change (%)",
  old_unit_amount_cents: "Old price ($)",
  new_unit_amount_cents: "New price ($)",
};

export function factLabel(fact: string): string {
  if (FACT_LABELS[fact]) return FACT_LABELS[fact];
  const base = fact.replace(/_cents$/, "").replaceAll("_", " ");
  const text = base.charAt(0).toUpperCase() + base.slice(1);
  if (fact.endsWith("_cents")) return `${text} ($)`;
  if (fact.includes("pct")) return `${text} (%)`;
  return text;
}

export function isCentsFact(fact: string): boolean {
  return fact.endsWith("_cents");
}

/** 5000 → "50", 5050 → "50.50", null → "". */
export function centsToDollars(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return "";
  const whole = Math.trunc(cents / 100);
  const rest = Math.abs(cents % 100);
  const sign = cents < 0 && whole === 0 ? "-" : "";
  return rest === 0 ? `${sign}${whole}` : `${sign}${whole}.${String(rest).padStart(2, "0")}`;
}

const DOLLARS = /^\d+(\.\d{1,2})?$/;

/** "50" → 5000, "50.5" → 5050, "" → null; anything else (negative, 3 decimals, text) → NaN. */
export function dollarsToCents(text: string): number | null {
  const t = text.trim().replace(/^\$/, "").replaceAll(",", "");
  if (t === "") return null;
  if (!DOLLARS.test(t)) return Number.NaN;
  const [whole, frac = ""] = t.split(".");
  return Number(whole) * 100 + Number(frac.padEnd(2, "0"));
}

function parseCount(text: string): number | null {
  const t = text.trim();
  if (t === "") return null;
  return /^\d+$/.test(t) ? Number(t) : Number.NaN;
}

function factValueToForm(fact: string, value: number): string {
  return isCentsFact(fact) ? centsToDollars(Math.round(value)) : String(value);
}

function factValueFromForm(fact: string, text: string): number {
  if (isCentsFact(fact)) {
    const cents = dollarsToCents(text);
    return cents === null ? Number.NaN : cents;
  }
  const t = text.trim();
  return t === "" ? Number.NaN : Number(t);
}

export function emptyRule(tool: string): RuleForm {
  const facts = TOOL_FACTS[tool] ?? [];
  return facts.length > 0
    ? { tool, kind: "when", fact: facts[0]!, op: "gt", value: "" }
    : { tool, kind: "always", fact: "", op: "gt", value: "" };
}

/** `Policy` (or null / `{}` = all defaults) → editor state. */
export function policyToForm(policy: Partial<Policy> | null | undefined): PolicyForm {
  const p = policy ?? {};
  const wh = p.working_hours ?? null;
  return {
    timezone: p.timezone || "UTC",
    spendCap: centsToDollars(p.spend_cap_cents_per_day ?? null),
    maxActions:
      p.max_side_effects_per_day === null || p.max_side_effects_per_day === undefined
        ? ""
        : String(p.max_side_effects_per_day),
    workingHoursEnabled: wh !== null,
    days: wh ? [...wh.days].sort((a, b) => a - b) : DEFAULT_DAYS,
    start: wh?.start ?? DEFAULT_START,
    end: wh?.end ?? DEFAULT_END,
    rules: (p.approval_rules ?? []).map((rule): RuleForm => {
      if ("always" in rule)
        return { tool: rule.tool, kind: "always", fact: "", op: "gt", value: "" };
      return {
        tool: rule.tool,
        kind: "when",
        fact: rule.fact,
        op: rule.op,
        value: factValueToForm(rule.fact, rule.value),
      };
    }),
    blockedTools: [...(p.blocked_tools ?? [])],
  };
}

/** Field errors keyed by a stable path (`spendCap`, `rules.0.value`, …); empty = valid. */
export function validatePolicyForm(form: PolicyForm): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!form.timezone) errors.timezone = "Choose a timezone";
  const cap = dollarsToCents(form.spendCap);
  if (cap !== null && Number.isNaN(cap))
    errors.spendCap = "Enter an amount in dollars, e.g. 200 or 49.99";
  const max = parseCount(form.maxActions);
  if (max !== null && Number.isNaN(max)) errors.maxActions = "Enter a whole number";
  if (form.workingHoursEnabled) {
    if (form.days.length === 0) errors.days = "Choose at least one day";
    if (!/^\d{2}:\d{2}$/.test(form.start)) errors.start = "Enter a start time";
    if (!/^\d{2}:\d{2}$/.test(form.end)) errors.end = "Enter an end time";
    if (!errors.start && !errors.end && form.start >= form.end)
      errors.end = "The end time must be after the start time";
  }
  if (form.rules.length > 20) errors.rules = "At most 20 approval rules";
  form.rules.forEach((rule, i) => {
    if (!rule.tool) errors[`rules.${i}.tool`] = "Choose a tool";
    if (rule.kind === "when") {
      if (!rule.fact) errors[`rules.${i}.fact`] = "Choose a fact";
      else if (Number.isNaN(factValueFromForm(rule.fact, rule.value)))
        errors[`rules.${i}.value`] = isCentsFact(rule.fact)
          ? "Enter an amount in dollars"
          : "Enter a number";
    }
  });
  return errors;
}

/** Editor state → `Policy`. Call `validatePolicyForm` first; invalid numbers become null/NaN. */
export function formToPolicy(form: PolicyForm): Policy {
  const cap = dollarsToCents(form.spendCap);
  const max = parseCount(form.maxActions);
  return {
    timezone: form.timezone || "UTC",
    spend_cap_cents_per_day: cap === null || Number.isNaN(cap) ? null : cap,
    max_side_effects_per_day: max === null || Number.isNaN(max) ? null : max,
    working_hours: form.workingHoursEnabled
      ? { days: [...form.days].sort((a, b) => a - b), start: form.start, end: form.end }
      : null,
    approval_rules: form.rules.map((rule): ApprovalRule =>
      rule.kind === "always"
        ? { tool: rule.tool, always: true }
        : {
            tool: rule.tool,
            fact: rule.fact,
            op: rule.op,
            value: factValueFromForm(rule.fact, rule.value),
          },
    ),
    blocked_tools: [...form.blockedTools],
  };
}

/** `*_cents` facts as dollars, `pct` facts with a % suffix (05 §7.2). */
export function formatFactValue(fact: string, value: number): string {
  if (isCentsFact(fact)) {
    return `$${(value / 100).toLocaleString("en-US", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    })}`;
  }
  const n = String(Number(value.toPrecision(6)));
  return fact.includes("pct") ? `${n}%` : n;
}

export function ruleText(rule: ApprovalRule): string {
  if ("always" in rule) return `Always ask me before ${rule.tool}`;
  const label = rule.fact.replace(/_cents$/, "").replaceAll("_", " ");
  return `Ask me before ${rule.tool} when ${label} is ${OP_TEXT[rule.op]} ${formatFactValue(
    rule.fact,
    rule.value,
  )}`;
}

/**
 * Human-readable rules, in the order and wording of the control API's `effective_rules`
 * (am_policy `rule_texts`), for the editor's live preview. `floorTools` are the platform
 * always-ask tools in scope.
 */
export function policyRuleTexts(policy: Policy, floorTools: string[] = []): string[] {
  const lines = [...floorTools].sort().map((t) => `Always ask me before ${t} (platform rule)`);
  for (const rule of policy.approval_rules ?? []) {
    if ("always" in rule || !Number.isNaN(rule.value)) lines.push(ruleText(rule));
  }
  for (const name of policy.blocked_tools ?? []) lines.push(`Never allow ${name}`);
  if (policy.spend_cap_cents_per_day !== null && policy.spend_cap_cents_per_day !== undefined)
    lines.push(
      `Spend at most ${formatFactValue("cap_cents", policy.spend_cap_cents_per_day)} per day`,
    );
  if (policy.max_side_effects_per_day !== null && policy.max_side_effects_per_day !== undefined)
    lines.push(`At most ${policy.max_side_effects_per_day} actions per day`);
  if (policy.working_hours) {
    const wh = policy.working_hours;
    lines.push(
      `Act only between ${wh.start} and ${wh.end} (${policy.timezone}) on days ${wh.days.join(",")}`,
    );
  }
  return lines;
}

/** Platform always-ask tools among `tools` (the installation's capabilities' tool names). */
export function floorToolsIn(tools: string[]): string[] {
  return PLATFORM_APPROVAL_TOOLS.filter((t) => tools.includes(t));
}

/** `tool:stripe.create_refund` capabilities → tool names. */
export function toolNamesFromCapabilities(capabilities: string[]): string[] {
  return capabilities.filter((c) => c.startsWith("tool:")).map((c) => c.slice("tool:".length));
}

/** IANA timezones for the select: UTC first, then the browser's list (plus `extra` if missing). */
export function timezoneOptions(extra: string[] = []): string[] {
  let zones: string[];
  try {
    zones = Intl.supportedValuesOf("timeZone");
  } catch {
    zones = [];
  }
  const all = new Set(["UTC", ...extra.filter(Boolean), ...zones]);
  return ["UTC", ...[...all].filter((z) => z !== "UTC").sort()];
}

/**
 * `POLICY_INVALID` field errors (`/policy/approval_rules/0/value`, …) → editor error keys.
 * Unknown paths go to `_form`.
 */
export function policyErrorsFromPaths(
  errors: { path: string; message: string }[],
): Record<string, string> {
  const out: Record<string, string> = {};
  const put = (key: string, message: string) => {
    if (!(key in out)) out[key] = message;
  };
  for (const { path, message } of errors) {
    const seg = path.split("/").filter(Boolean);
    if (seg[0] === "policy") seg.shift();
    const [head] = seg;
    if (head === "timezone") put("timezone", message);
    else if (head === "spend_cap_cents_per_day") put("spendCap", message);
    else if (head === "max_side_effects_per_day") put("maxActions", message);
    else if (head === "working_hours") {
      const field = seg[1];
      put(field === "days" ? "days" : field === "start" ? "start" : "end", message);
    } else if (head === "approval_rules") {
      const index = seg.find((s) => /^\d+$/.test(s));
      const last = seg[seg.length - 1];
      if (index === undefined) put("rules", message);
      else put(`rules.${index}.${last === "tool" || last === "fact" ? last : "value"}`, message);
    } else if (head === "blocked_tools") put("blockedTools", message);
    else put("_form", message);
  }
  return out;
}

export function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}
