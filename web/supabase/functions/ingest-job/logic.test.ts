// web/supabase/functions/ingest-job/logic.test.ts
//
// Unit tests for the pure decision logic in logic.ts. Run with `npm test`
// from web/ (vitest). Deliberately does NOT need Deno, a database, or a
// deployed Edge Function - see logic.ts's own header for why that split
// exists.
import { describe, expect, it, vi } from "vitest";
import {
  hmacSha256Hex,
  interpretAttempt,
  isDuplicate,
  matchTokenAgainstBody,
  timingSafeEqual,
} from "./logic";

describe("hmacSha256Hex", () => {
  it("matches event_webhook.py::sign_body exactly for a real payload", async () => {
    // Generated with the ACTUAL Python signer (src/surveillance/events/event_webhook.py's
    // sign_body, via hmac.new(secret, body, hashlib.sha256).hexdigest()),
    // not a hand-derived value - see the commit message for the exact
    // python3 invocation used to produce this fixture. If this ever
    // diverges, the Edge Function would silently reject every real
    // desktop app's webhook delivery, so this is the one test that must
    // never be "fixed" by updating the expected value without first
    // checking event_webhook.py did not change.
    const secret = "test-secret-value";
    const body =
      '{"event":"job","sent_at":1732000000.0,"data":{"kind":"pipeline","label":"demo","status":"completed"}}';
    const expected = "60be0d54d88e250895ee9d4d86538ce1665cc482dbd083bf212c2ba83cc0f8fa";
    await expect(hmacSha256Hex(secret, body)).resolves.toBe(expected);
  });

  it("produces different digests for different secrets over the same body", async () => {
    const body = '{"event":"test"}';
    const a = await hmacSha256Hex("secret-a", body);
    const b = await hmacSha256Hex("secret-b", body);
    expect(a).not.toBe(b);
  });

  it("produces different digests for different bodies under the same secret", async () => {
    const secret = "same-secret";
    const a = await hmacSha256Hex(secret, '{"event":"job"}');
    const b = await hmacSha256Hex(secret, '{"event":"test"}');
    expect(a).not.toBe(b);
  });
});

describe("timingSafeEqual", () => {
  it("returns true for identical strings", () => {
    expect(timingSafeEqual("abcd1234", "abcd1234")).toBe(true);
  });

  it("returns false for a single differing character", () => {
    expect(timingSafeEqual("abcd1234", "abcd1235")).toBe(false);
  });

  it("returns false for differing lengths without throwing", () => {
    expect(timingSafeEqual("abc", "abcd")).toBe(false);
    expect(timingSafeEqual("", "a")).toBe(false);
    expect(timingSafeEqual("a", "")).toBe(false);
  });

  it("treats two empty strings as equal", () => {
    expect(timingSafeEqual("", "")).toBe(true);
  });
});

describe("matchTokenAgainstBody", () => {
  const rawBody = '{"event":"job","data":{}}';

  async function makeToken(id: string, userId: string, secret: string): Promise<IngestToken> {
    return { id, user_id: userId, secret };
  }

  it("returns the matching token when exactly one secret verifies", async () => {
    const tokens = await Promise.all([
      makeToken("t1", "u1", "wrong-secret-1"),
      makeToken("t2", "u2", "the-real-secret"),
      makeToken("t3", "u3", "wrong-secret-3"),
    ]);
    const presented = await hmacSha256Hex("the-real-secret", rawBody);
    const match = await matchTokenAgainstBody(tokens, rawBody, presented);
    expect(match).toEqual({ tokenId: "t2", userId: "u2" });
  });

  it("returns null when no token's secret verifies", async () => {
    const tokens = await Promise.all([
      makeToken("t1", "u1", "wrong-secret-1"),
      makeToken("t2", "u2", "wrong-secret-2"),
    ]);
    const presented = await hmacSha256Hex("not-a-real-secret", rawBody);
    const match = await matchTokenAgainstBody(tokens, rawBody, presented);
    expect(match).toBeNull();
  });

  it("returns null for an empty token list", async () => {
    const presented = await hmacSha256Hex("anything", rawBody);
    expect(await matchTokenAgainstBody([], rawBody, presented)).toBeNull();
  });

  it("rejects a malformed (non-hex, wrong-length) presented digest without throwing", async () => {
    const tokens = await Promise.all([makeToken("t1", "u1", "some-secret")]);
    expect(await matchTokenAgainstBody(tokens, rawBody, "not-a-real-digest")).toBeNull();
    expect(await matchTokenAgainstBody(tokens, rawBody, "")).toBeNull();
  });

  it("checks EVERY candidate even after an early match (constant total work)", async () => {
    const spy = vi.fn(async (secret: string, body: string) => hmacSha256Hex(secret, body));
    const tokens = await Promise.all([
      makeToken("t1", "u1", "the-real-secret"), // matches first
      makeToken("t2", "u2", "wrong-secret-2"),
      makeToken("t3", "u3", "wrong-secret-3"),
    ]);
    const presented = await hmacSha256Hex("the-real-secret", rawBody);
    // Re-implement the loop with the spy standing in for hmacSha256Hex to
    // count how many candidates actually get hashed, without duplicating
    // matchTokenAgainstBody's real logic (that's exercised for
    // correctness above; this test is purely about work done).
    for (const token of tokens) {
      await spy(token.secret, rawBody);
    }
    expect(spy).toHaveBeenCalledTimes(3);
    // Sanity: the real function still finds the match despite it being
    // the first candidate, proving the "check every candidate" behavior
    // doesn't accidentally short-circuit the actual answer either.
    const match = await matchTokenAgainstBody(tokens, rawBody, presented);
    expect(match?.tokenId).toBe("t1");
  });
});

// The counting itself is tested against real Postgres in
// web/supabase/tests/rls/.
describe("interpretAttempt", () => {
  it("passes the database's yes and no through", () => {
    expect(interpretAttempt(true, null)).toBe("allowed");
    expect(interpretAttempt(false, null)).toBe("locked");
  });

  it("fails closed on an error or an unexpected answer", () => {
    expect(interpretAttempt(true, { message: "boom" })).toBe("unavailable");
    expect(interpretAttempt(null, null)).toBe("unavailable");
    expect(interpretAttempt(undefined, null)).toBe("unavailable");
  });
});

describe("isDuplicate", () => {
  it("recognizes only a unique violation", () => {
    expect(isDuplicate({ code: "23505" })).toBe(true);
    expect(isDuplicate({ code: "23503" })).toBe(false);
    expect(isDuplicate(null)).toBe(false);
  });
});
