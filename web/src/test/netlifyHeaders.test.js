// The deployed SPA must send a restrictive CSP and the basic hardening headers.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const toml = readFileSync("netlify.toml", "utf8");

describe("netlify.toml security headers", () => {
  it("applies headers to every path", () => {
    expect(toml).toMatch(/\[\[headers\]\]\s*\n\s*for = "\/\*"/);
  });

  it("has a CSP that forbids framing and eval", () => {
    const csp = toml.match(/Content-Security-Policy = "([^"]+)"/)?.[1] ?? "";
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).toContain("default-src 'self'");
    expect(csp).not.toContain("unsafe-eval");
    expect(csp).not.toMatch(/script-src[^;]*'unsafe-inline'/);
  });

  it("sets nosniff and a no-referrer policy", () => {
    expect(toml).toContain('X-Content-Type-Options = "nosniff"');
    expect(toml).toContain('Referrer-Policy = "no-referrer"');
  });
});
