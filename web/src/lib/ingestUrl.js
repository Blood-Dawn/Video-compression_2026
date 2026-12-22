// Edge Function invocation URL, derived from VITE_SUPABASE_URL so nobody has
// to type it in twice. <base>/functions/v1/<fn> works for hosted projects,
// custom domains and local Supabase alike. Empty when no base URL is set.
export function ingestFunctionUrl(base = import.meta.env.VITE_SUPABASE_URL || "") {
  const trimmed = base.replace(/\/+$/, "");
  return trimmed ? `${trimmed}/functions/v1/ingest-job` : "";
}
