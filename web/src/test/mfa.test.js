// Which sessions still owe a two-factor code (SVCS-WEB-011).
import { describe, expect, it } from "vitest";
import { needsSecondFactor } from "../lib/mfa";

const token = (aal) => `h.${btoa(JSON.stringify({ aal }))}.s`;
const session = (status, aal) => ({
  access_token: token(aal),
  user: { factors: status ? [{ status }] : undefined },
});

describe("needsSecondFactor", () => {
  it("asks only a user with a verified authenticator who has not passed it", () => {
    expect(needsSecondFactor(session("verified", "aal1"))).toBe(true);
    expect(needsSecondFactor(session("verified", "aal2"))).toBe(false);
    expect(needsSecondFactor(session("unverified", "aal1"))).toBe(false);
    expect(needsSecondFactor(session(null, "aal1"))).toBe(false);
    expect(needsSecondFactor(null)).toBe(false);
  });

  it("asks when the token cannot be read", () => {
    expect(needsSecondFactor({ ...session("verified"), access_token: "junk" })).toBe(true);
  });
});
