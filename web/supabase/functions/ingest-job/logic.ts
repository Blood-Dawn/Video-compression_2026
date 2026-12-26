// web/supabase/functions/ingest-job/logic.ts
//
// The ingest-job Edge Function's decision logic, pulled out of index.ts so
// it can be unit-tested with a plain test runner instead of only ever
// being exercised by an actual deployed Edge Function. Every function here
// is pure (no Deno.*, no npm: imports, no network, no clock reads beyond a
// `now` parameter the caller supplies) and uses only the Web Crypto API
// (crypto.subtle), which both Deno and Node 19+ provide natively - the
// same file runs unmodified under either runtime.
//
// index.ts is the thin wiring layer: it reads the request, calls into
// here for every decision, and does the actual Postgres/HTTP I/O. Keeping
// that split is what makes the HMAC verification and rate-limit logic
// testable at all without standing up a real Edge Function deployment.

// ── HMAC verification, matching event_webhook.py::sign_body exactly ──────
//
// sign_body() there does `hmac.new(secret, body, hashlib.sha256).hexdigest()`
// prefixed with "sha256=". Same construction here, byte for byte: HMAC-
// SHA256 of the exact raw request body (not a re-serialized/re-parsed
// version of it - re-serializing JSON can reorder keys or change
// whitespace and would make the signature simply never match).

export async function hmacSha256Hex(secret: string, body: string): Promise<string> {
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const mac = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(body));
  return Array.from(new Uint8Array(mac))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

// Constant-time string compare. Deliberately hand-rolled rather than using
// a runtime-specific API (Node's crypto.timingSafeEqual takes Buffers and
// throws on unequal length rather than just returning false, and isn't
// available under Deno without the node: compat layer) so the same code
// runs identically under both. The length check up front leaks only
// whether the input is the expected 64 hex characters, which is public
// knowledge about the sha256-hex format, not the presented digest itself;
// every byte of an equal-length comparison is still visited regardless of
// where the first mismatch falls.
export function timingSafeEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

export interface IngestToken {
  id: string;
  user_id: string;
  secret: string;
}

export interface TokenMatch {
  tokenId: string;
  userId: string;
}

// Verifies `presentedDigest` (already lowercase hex, with any "sha256="
// prefix already stripped by the caller) against every candidate token's
// HMAC of `rawBody`, and returns whichever one matched, or null.
// Deliberately checks EVERY candidate even after a match (mirrors
// src/surveillance/server/security/device_tokens.py's verify_token, for the identical reason: if
// this returned as soon as it found a match, the handler's response time
// would leak how far down the token list the right one sat, which for a
// small number of connected desktop installs is a real distinguishing
// signal).
export async function matchTokenAgainstBody(
  tokens: IngestToken[],
  rawBody: string,
  presentedDigest: string,
): Promise<TokenMatch | null> {
  let matched: TokenMatch | null = null;
  for (const token of tokens) {
    const expected = await hmacSha256Hex(token.secret, rawBody);
    if (timingSafeEqual(expected, presentedDigest) && matched === null) {
      matched = { tokenId: token.id, userId: token.user_id };
    }
  }
  return matched;
}

// ── rate limiting ────────────────────────────────────────────────────────
// The counting happens in Postgres (ingest_begin_attempt() in
// web/supabase/schema.sql), where a row lock holds under parallel requests.

export const LOCKOUT_S = 300;

export type Attempt = "allowed" | "locked" | "unavailable";

// Anything but a clear yes or no is "unavailable": a missing function, a
// revoked grant or a database blip must not switch the limit off. The caller
// answers 503 (fail closed).
export function interpretAttempt(data: unknown, error: { message?: string } | null): Attempt {
  if (error || typeof data !== "boolean") return "unavailable";
  return data ? "allowed" : "locked";
}

// Postgres unique_violation: this exact request is already stored.
export function isDuplicate(error: { code?: string } | null): boolean {
  return error?.code === "23505";
}
