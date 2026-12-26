// src/lib/mfa.js: does this session still owe a two-factor code?
// The database enforces this (public.mfa_ok() in supabase/schema.sql); the
// check here only decides which screen to show.

function assuranceLevel(accessToken) {
  try {
    const payload = accessToken.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    return JSON.parse(atob(payload)).aal;
  } catch {
    return undefined;
  }
}

// Reads the session in hand rather than calling supabase.auth, which can
// deadlock inside an onAuthStateChange callback.
export function needsSecondFactor(session) {
  const enrolled = session?.user?.factors?.some((f) => f.status === "verified");
  return Boolean(enrolled) && assuranceLevel(session.access_token) !== "aal2";
}
