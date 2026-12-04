import { describe, expect, test } from "vitest";

import indexHtml from "../../index.html?raw";
import nginxConf from "../../nginx.conf?raw";

/**
 * P2-SP-05 header test: the built SPA's nginx config sends exactly the security headers of
 * docs/plan/11 §P2-SP-05, and nothing makes nginx drop them.
 */

const EXPECTED_HEADERS: Record<string, string> = {
  "Content-Security-Policy":
    "default-src 'self'; script-src 'self' 'unsafe-eval'; img-src 'self' data:; " +
    "style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "same-origin",
};

interface Directive {
  name: string;
  args: string[];
  depth: number;
}

/** Minimal nginx tokenizer: directives with their (unquoted) arguments and block depth. */
function parseNginx(conf: string): Directive[] {
  const out: Directive[] = [];
  let depth = 0;
  let words: string[] = [];
  const re = /#[^\n]*|"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)'|([{};])|([^\s{};"'#]+)/g;
  for (const m of conf.matchAll(re)) {
    if (m[0].startsWith("#")) continue;
    const quoted = m[1] ?? m[2];
    if (quoted !== undefined) words.push(quoted);
    else if (m[4] !== undefined) words.push(m[4]);
    else if (m[3] === ";") {
      if (words.length) out.push({ name: words[0]!, args: words.slice(1), depth });
      words = [];
    } else if (m[3] === "{") {
      if (words.length) out.push({ name: words[0]!, args: words.slice(1), depth });
      words = [];
      depth += 1;
    } else if (m[3] === "}") {
      depth -= 1;
      words = [];
    }
  }
  return out;
}

describe("nginx security headers (built SPA)", () => {
  const directives = parseNginx(nginxConf);
  const headers = directives.filter((d) => d.name === "add_header");

  test("sends exactly the CSP, nosniff and Referrer-Policy from 11 §P2-SP-05", () => {
    const sent = Object.fromEntries(headers.map((d) => [d.args[0], d.args[1]]));
    expect(sent).toEqual(EXPECTED_HEADERS);
  });

  test("headers are set at server level with `always` (also on 404/500 responses)", () => {
    for (const h of headers) {
      expect(h.depth, `${h.args[0]} must be in the server block`).toBe(1);
      expect(h.args[2], `${h.args[0]} needs "always"`).toBe("always");
    }
  });

  test("no location block has its own add_header (it would drop the server-level ones)", () => {
    expect(directives.filter((d) => d.name === "add_header" && d.depth > 1)).toEqual([]);
  });

  test("CSP has no 'unsafe-inline' scripts and forbids framing", () => {
    const csp = EXPECTED_HEADERS["Content-Security-Policy"]!;
    const script = csp.split(";").find((p) => p.trim().startsWith("script-src"))!;
    expect(script).not.toContain("unsafe-inline");
    expect(csp).toContain("frame-ancestors 'none'");
  });

  test("index.html has no inline scripts or styles that the CSP would block", () => {
    const scripts = [...indexHtml.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/g)];
    expect(scripts.length).toBeGreaterThan(0);
    for (const [, attrs, body] of scripts) {
      expect(attrs).toMatch(/\bsrc=/);
      expect(body!.trim()).toBe("");
    }
    expect(indexHtml).not.toMatch(/\son\w+=/i);
  });
});
