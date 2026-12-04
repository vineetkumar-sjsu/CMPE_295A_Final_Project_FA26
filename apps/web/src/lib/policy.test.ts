import { describe, expect, test } from "vitest";

import type { Policy } from "../api/types";
import {
  centsToDollars,
  dollarsToCents,
  emptyRule,
  factLabel,
  formToPolicy,
  policyErrorsFromPaths,
  policyRuleTexts,
  policyToForm,
  ruleText,
  timezoneOptions,
  validatePolicyForm,
  type PolicyForm,
} from "./policy";

const fullPolicy: Policy = {
  timezone: "America/Los_Angeles",
  spend_cap_cents_per_day: 20000,
  max_side_effects_per_day: 25,
  working_hours: { days: [1, 2, 3, 4, 5], start: "08:30", end: "18:00" },
  approval_rules: [
    { tool: "stripe.create_refund", fact: "amount_cents", op: "gt", value: 5000 },
    { tool: "helpdesk.reply_ticket", always: true },
    { tool: "stripe.update_product_price", fact: "abs_change_pct", op: "gte", value: 12.5 },
  ],
  blocked_tools: ["stripe.finalize_invoice"],
};

describe("dollars ↔ cents", () => {
  test.each([
    [0, "0"],
    [5000, "50"],
    [5050, "50.50"],
    [5005, "50.05"],
    [12345678, "123456.78"],
    [null, ""],
  ])("centsToDollars(%s) = %j", (cents, text) => {
    expect(centsToDollars(cents)).toBe(text);
  });

  test.each([
    ["50", 5000],
    ["50.5", 5050],
    ["50.05", 5005],
    ["$1,200", 120000],
    ["  7 ", 700],
    ["", null],
    ["   ", null],
  ])("dollarsToCents(%j) = %s", (text, cents) => {
    expect(dollarsToCents(text)).toBe(cents);
  });

  test.each(["-5", "1.234", "abc", "1e3", "5."])("dollarsToCents(%j) is NaN", (text) => {
    expect(dollarsToCents(text)).toBeNaN();
  });

  test("no floating point drift (0.29 → 29 cents)", () => {
    expect(dollarsToCents("0.29")).toBe(29);
    expect(dollarsToCents("19.99")).toBe(1999);
  });
});

describe("policyToForm", () => {
  test("null, undefined and {} give the defaults", () => {
    for (const p of [null, undefined, {}]) {
      const form = policyToForm(p as Partial<Policy> | null);
      expect(form).toEqual({
        timezone: "UTC",
        spendCap: "",
        maxActions: "",
        workingHoursEnabled: false,
        days: [1, 2, 3, 4, 5],
        start: "09:00",
        end: "17:00",
        rules: [],
        blockedTools: [],
      });
    }
  });

  test("converts cents facts and the cap to dollars, keeps percentages", () => {
    const form = policyToForm(fullPolicy);
    expect(form.timezone).toBe("America/Los_Angeles");
    expect(form.spendCap).toBe("200");
    expect(form.maxActions).toBe("25");
    expect(form.workingHoursEnabled).toBe(true);
    expect(form.days).toEqual([1, 2, 3, 4, 5]);
    expect([form.start, form.end]).toEqual(["08:30", "18:00"]);
    expect(form.rules).toEqual([
      { tool: "stripe.create_refund", kind: "when", fact: "amount_cents", op: "gt", value: "50" },
      { tool: "helpdesk.reply_ticket", kind: "always", fact: "", op: "gt", value: "" },
      {
        tool: "stripe.update_product_price",
        kind: "when",
        fact: "abs_change_pct",
        op: "gte",
        value: "12.5",
      },
    ]);
    expect(form.blockedTools).toEqual(["stripe.finalize_invoice"]);
  });

  test("a manifest default policy without timezone (support-refund) gets UTC", () => {
    const form = policyToForm({
      approval_rules: [
        { tool: "stripe.create_refund", fact: "amount_cents", op: "gt", value: 5000 },
      ],
      spend_cap_cents_per_day: 50000,
    } as Partial<Policy>);
    expect(form.timezone).toBe("UTC");
    expect(form.spendCap).toBe("500");
    expect(form.rules[0]!.value).toBe("50");
  });

  test("a cap of 0 is kept (not treated as no cap)", () => {
    expect(policyToForm({ timezone: "UTC", spend_cap_cents_per_day: 0 }).spendCap).toBe("0");
    expect(policyToForm({ timezone: "UTC", max_side_effects_per_day: 0 }).maxActions).toBe("0");
  });
});

describe("formToPolicy", () => {
  test("round-trips every field of a full policy", () => {
    expect(formToPolicy(policyToForm(fullPolicy))).toEqual(fullPolicy);
  });

  test("round-trips the default policy", () => {
    expect(formToPolicy(policyToForm(null))).toEqual({
      timezone: "UTC",
      spend_cap_cents_per_day: null,
      max_side_effects_per_day: null,
      working_hours: null,
      approval_rules: [],
      blocked_tools: [],
    });
  });

  test("empty inputs mean no cap / no limit; disabled working hours become null", () => {
    const form: PolicyForm = {
      ...policyToForm(fullPolicy),
      spendCap: "",
      maxActions: " ",
      workingHoursEnabled: false,
    };
    const policy = formToPolicy(form);
    expect(policy.spend_cap_cents_per_day).toBeNull();
    expect(policy.max_side_effects_per_day).toBeNull();
    expect(policy.working_hours).toBeNull();
  });

  test("dollar inputs become integer cents; days are sorted", () => {
    const form: PolicyForm = {
      ...policyToForm(null),
      spendCap: "199.99",
      workingHoursEnabled: true,
      days: [5, 1, 3],
      rules: [
        {
          tool: "stripe.create_refund",
          kind: "when",
          fact: "amount_cents",
          op: "gte",
          value: "80.5",
        },
        {
          tool: "stripe.finalize_invoice",
          kind: "when",
          fact: "total_cents",
          op: "lt",
          value: "1000",
        },
      ],
    };
    const policy = formToPolicy(form);
    expect(policy.spend_cap_cents_per_day).toBe(19999);
    expect(policy.working_hours).toEqual({ days: [1, 3, 5], start: "09:00", end: "17:00" });
    expect(policy.approval_rules).toEqual([
      { tool: "stripe.create_refund", fact: "amount_cents", op: "gte", value: 8050 },
      { tool: "stripe.finalize_invoice", fact: "total_cents", op: "lt", value: 100000 },
    ]);
  });

  test("an 'always' rule drops fact, op and value", () => {
    const policy = formToPolicy({
      ...policyToForm(null),
      rules: [{ tool: "helpdesk.reply_ticket", kind: "always", fact: "x", op: "eq", value: "3" }],
    });
    expect(policy.approval_rules).toEqual([{ tool: "helpdesk.reply_ticket", always: true }]);
  });
});

describe("validatePolicyForm", () => {
  test("a valid form has no errors", () => {
    expect(validatePolicyForm(policyToForm(fullPolicy))).toEqual({});
  });

  test("reports bad amounts, counts, working hours and rule values by field", () => {
    const errors = validatePolicyForm({
      ...policyToForm(null),
      spendCap: "12.345",
      maxActions: "2.5",
      workingHoursEnabled: true,
      days: [],
      start: "18:00",
      end: "09:00",
      rules: [
        { tool: "stripe.create_refund", kind: "when", fact: "amount_cents", op: "gt", value: "" },
        {
          tool: "stripe.update_product_price",
          kind: "when",
          fact: "abs_change_pct",
          op: "gt",
          value: "x",
        },
        { tool: "", kind: "always", fact: "", op: "gt", value: "" },
      ],
    });
    expect(Object.keys(errors).sort()).toEqual(
      [
        "days",
        "end",
        "maxActions",
        "rules.0.value",
        "rules.1.value",
        "rules.2.tool",
        "spendCap",
      ].sort(),
    );
    expect(errors["rules.0.value"]).toMatch(/dollars/);
    expect(errors["rules.1.value"]).toMatch(/number/);
    expect(errors.end).toMatch(/after the start/);
  });

  test("more than 20 rules is rejected", () => {
    const rules = Array.from({ length: 21 }, () => emptyRule("helpdesk.reply_ticket"));
    expect(validatePolicyForm({ ...policyToForm(null), rules }).rules).toBeTruthy();
  });
});

describe("rule text (same wording as the control API, 05 §7.2)", () => {
  test("fact and always rules", () => {
    expect(
      ruleText({ tool: "stripe.create_refund", fact: "amount_cents", op: "gt", value: 5000 }),
    ).toBe("Ask me before stripe.create_refund when amount is greater than $50.00");
    expect(
      ruleText({
        tool: "stripe.update_product_price",
        fact: "abs_change_pct",
        op: "gte",
        value: 10,
      }),
    ).toBe("Ask me before stripe.update_product_price when abs change pct is at least 10%");
    expect(ruleText({ tool: "stripe.finalize_invoice", always: true })).toBe(
      "Always ask me before stripe.finalize_invoice",
    );
  });

  test("full preview: platform rules first, then rules, blocks, cap, limit, hours", () => {
    expect(policyRuleTexts(fullPolicy, ["stripe.finalize_invoice"])).toEqual([
      "Always ask me before stripe.finalize_invoice (platform rule)",
      "Ask me before stripe.create_refund when amount is greater than $50.00",
      "Always ask me before helpdesk.reply_ticket",
      "Ask me before stripe.update_product_price when abs change pct is at least 12.5%",
      "Never allow stripe.finalize_invoice",
      "Spend at most $200.00 per day",
      "At most 25 actions per day",
      "Act only between 08:30 and 18:00 (America/Los_Angeles) on days 1,2,3,4,5",
    ]);
  });

  test("large amounts use thousands separators", () => {
    expect(policyRuleTexts({ timezone: "UTC", spend_cap_cents_per_day: 123456 })).toEqual([
      "Spend at most $1,234.56 per day",
    ]);
  });
});

describe("labels, errors and options", () => {
  test("fact labels from 08 §3.8 and fallbacks", () => {
    expect(factLabel("amount_cents")).toBe("Amount ($)");
    expect(factLabel("abs_change_pct")).toBe("Price change (%)");
    expect(factLabel("total_cents")).toBe("Invoice total ($)");
    expect(factLabel("fee_cents")).toBe("Fee ($)");
    expect(factLabel("items")).toBe("Items");
  });

  test("emptyRule picks the first fact, or 'always' for tools without facts", () => {
    expect(emptyRule("stripe.create_refund")).toMatchObject({ kind: "when", fact: "amount_cents" });
    expect(emptyRule("helpdesk.reply_ticket")).toMatchObject({ kind: "always", fact: "" });
  });

  test("POLICY_INVALID paths map to editor fields", () => {
    expect(
      policyErrorsFromPaths([
        { path: "/policy/approval_rules/1/FactRule/value", message: "bad value" },
        { path: "/policy/approval_rules/0/tool", message: "not a side-effect tool" },
        { path: "/policy/working_hours", message: "start must be before end" },
        { path: "/policy/spend_cap_cents_per_day", message: "must be ≥ 0" },
        { path: "/policy/timezone", message: "unknown IANA timezone" },
        { path: "/policy/blocked_tools/0", message: "not a side-effect tool" },
        { path: "/policy/whatever", message: "other" },
      ]),
    ).toEqual({
      "rules.1.value": "bad value",
      "rules.0.tool": "not a side-effect tool",
      end: "start must be before end",
      spendCap: "must be ≥ 0",
      timezone: "unknown IANA timezone",
      blockedTools: "not a side-effect tool",
      _form: "other",
    });
  });

  test("timezone options start with UTC and include the current value", () => {
    const zones = timezoneOptions(["Etc/GMT+5"]);
    expect(zones[0]).toBe("UTC");
    expect(zones).toContain("Etc/GMT+5");
    expect(zones).toContain("America/Los_Angeles");
    expect(new Set(zones).size).toBe(zones.length);
  });
});
