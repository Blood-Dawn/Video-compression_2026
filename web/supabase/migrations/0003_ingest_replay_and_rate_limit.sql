-- web/supabase/migrations/0003_ingest_replay_and_rate_limit.sql
--
-- SVCS-WEB-009: a captured job message could be sent again and stored twice.
-- SVCS-WEB-010: parallel requests could all pass the rate limit at once.
--
-- Run this once in the SQL Editor of an existing project, THEN redeploy the
-- ingest-job function. The old function keeps working in between. Safe to run
-- more than once. A new project only needs schema.sql.

alter table public.jobs add column if not exists request_digest text;

create unique index if not exists jobs_request_digest_key
  on public.jobs (request_digest);

create or replace function public.ingest_begin_attempt(p_ip text)
returns boolean
language plpgsql
set search_path = public
as $$
declare
  r public.ingest_rate_limits%rowtype;
  t timestamptz;
  recent jsonb;
begin
  insert into public.ingest_rate_limits (client_ip) values (p_ip)
    on conflict (client_ip) do nothing;
  -- The row lock makes parallel requests from one address take turns.
  select * into r from public.ingest_rate_limits where client_ip = p_ip for update;
  t := clock_timestamp();

  if r.locked_until is not null then
    if t < r.locked_until then
      return false;
    end if;
    r.fail_times := '[]'::jsonb;
  end if;

  select coalesce(jsonb_agg(e.v), '[]'::jsonb) into recent
    from jsonb_array_elements(r.fail_times) as e(v)
    where extract(epoch from t) - e.v::text::numeric < 300;
  recent := recent || to_jsonb(extract(epoch from t));

  if jsonb_array_length(recent) >= 10 then
    update public.ingest_rate_limits
      set fail_times = '[]'::jsonb, locked_until = t + interval '300 seconds', updated_at = t
      where client_ip = p_ip;
  else
    update public.ingest_rate_limits
      set fail_times = recent, locked_until = null, updated_at = t
      where client_ip = p_ip;
  end if;
  return true;
end;
$$;

-- Only the Edge Function (service role) may count attempts. Anyone else who
-- could call this could lock an address out.
revoke execute on function public.ingest_begin_attempt(text) from public, anon, authenticated;
grant execute on function public.ingest_begin_attempt(text) to service_role;
