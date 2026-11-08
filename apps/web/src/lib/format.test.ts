import { describe, expect, test } from "vitest";

import { toErrorSchema } from "./jsonPointer";
import {
  formatCents,
  formatCountdown,
  formatDuration,
  formatMicros,
  formatPricing,
  humanize,
} from "./format";
import { parseCsv, safeNext } from "./misc";

describe("money", () => {
  test("formatCents", () => {
    expect(formatCents(5)).toBe("$0.05");
    expect(formatCents(1900)).toBe("$19");
    expect(formatCents(123450)).toBe("$1,234.50");
    expect(formatCents(0)).toBe("$0");
    expect(formatCents(-250)).toBe("-$2.50");
  });

  test("formatMicros uses 4 decimals", () => {
    expect(formatMicros(1200)).toBe("$0.0012");
    expect(formatMicros(0)).toBe("$0.0000");
    expect(formatMicros(12_345_678)).toBe("$12.3457");
  });

  test("formatPricing", () => {
    expect(formatPricing({ model: "free", price_cents: 0 })).toBe("Free");
    expect(formatPricing({ model: "per_run", price_cents: 5 })).toBe("$0.05 / run");
    expect(formatPricing({ model: "monthly", price_cents: 1900 })).toBe("$19 / month");
    expect(formatPricing(null)).toBe("Free");
  });
});

describe("time", () => {
  test("formatDuration", () => {
    expect(formatDuration(45)).toBe("45s");
    expect(formatDuration(185)).toBe("3m 05s");
    expect(formatDuration(600)).toBe("10m 00s");
    expect(formatDuration(7800)).toBe("2h 10m");
    expect(formatDuration(86400 * 3)).toBe("3d 0h");
  });

  test("formatCountdown", () => {
    const now = Date.parse("2026-12-02T10:00:00Z");
    expect(formatCountdown("2026-12-02T11:30:00Z", now)).toBe("Expires in 1h 30m");
    expect(formatCountdown("2026-12-02T09:00:00Z", now)).toBe("Expired");
  });

  test("humanize", () => {
    expect(humanize("waiting_input")).toBe("Waiting input");
  });
});

describe("toErrorSchema", () => {
  test("maps JSON pointers to nested rjsf error schema", () => {
    expect(
      toErrorSchema([
        { path: "/max_tickets", message: "too big" },
        { path: "/max_tickets", message: "not even" },
        { path: "/a/b", message: "nested" },
        { path: "/", message: "root" },
      ]),
    ).toEqual({
      max_tickets: { __errors: ["too big", "not even"] },
      a: { b: { __errors: ["nested"] } },
      __errors: ["root"],
    });
  });

  test("strips a leading prefix such as /config", () => {
    expect(toErrorSchema([{ path: "/config/tone", message: "bad" }], "config")).toEqual({
      tone: { __errors: ["bad"] },
    });
  });
});

describe("misc", () => {
  test("safeNext only allows same-origin paths", () => {
    expect(safeNext("/runs/1")).toBe("/runs/1");
    expect(safeNext("//evil.example")).toBeNull();
    expect(safeNext("https://evil.example")).toBeNull();
    expect(safeNext(null)).toBeNull();
  });

  test("parseCsv handles quotes and CRLF", () => {
    expect(parseCsv('a,b\r\n"x, y","say ""hi"""\n')).toEqual([
      ["a", "b"],
      ["x, y", 'say "hi"'],
    ]);
  });
});
