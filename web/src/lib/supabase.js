// src/lib/supabase.js: the one Supabase client the whole app shares.
//
// Only the anon/public key ever lives here. It can only do what the RLS
// policies in supabase/schema.sql allow an authenticated user to do: read
// their own profile, read their own jobs (or all jobs, if their role is
// 'admin'), and manage their own ingest tokens. It can never read another
// user's jobs, and it can never write to the jobs table at all. That
// table only accepts inserts from the ingest-job Edge Function's
// service-role key, which this file never sees.
import { createClient } from "@supabase/supabase-js";

const url = import.meta.env.VITE_SUPABASE_URL;
const anonKey = import.meta.env.VITE_SUPABASE_ANON_KEY;

if (!url || !anonKey) {
  // Fail loudly in dev rather than silently rendering a broken app.
  console.error(
    "Missing VITE_SUPABASE_URL / VITE_SUPABASE_ANON_KEY. Copy web/.env.example to web/.env and fill them in from your Supabase project's Settings -> API page.",
  );
}

// Older versions kept the sign-in in localStorage, where it outlived the
// browser. Clear any copy left there (SVCS-WEB-012).
for (const key of Object.keys(window.localStorage)) {
  if (/^sb-.*-auth-token/.test(key)) window.localStorage.removeItem(key);
}

// sessionStorage: the sign-in ends when the tab closes. A static site has no
// server to set an HttpOnly cookie, so the CSP in netlify.toml stays the main
// defense against script injection.
export const supabase = createClient(url, anonKey, {
  auth: { storage: window.sessionStorage },
});
