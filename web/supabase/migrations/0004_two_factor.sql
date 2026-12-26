-- web/supabase/migrations/0004_two_factor.sql
--
-- SVCS-WEB-011: enforce two-factor login in the database, not only the page.
--
-- Run this once in the SQL Editor of an existing project. Safe to run more
-- than once. Users without an authenticator are not affected. A new project
-- only needs schema.sql.

-- True unless the caller turned two-factor login on and this session has not
-- passed it yet. SECURITY DEFINER because signed-in users cannot read
-- auth.mfa_factors themselves.
create or replace function public.mfa_ok() returns boolean
language sql
security definer
set search_path = public
stable
as $$
  select coalesce(auth.jwt() ->> 'aal', 'aal1') = 'aal2'
    or not exists (
      select 1 from auth.mfa_factors
      where user_id = auth.uid() and status = 'verified'
    )
$$;

revoke execute on function public.mfa_ok() from public, anon;
grant execute on function public.mfa_ok() to authenticated;

create or replace function public.admin_set_role(target_user uuid, new_role text)
returns void
language plpgsql
security definer
set search_path = public
as $$
begin
  -- IS DISTINCT FROM, not <>: a signed-out caller has a NULL role, and
  -- NULL <> 'admin' is NULL, which an IF treats as false (SVCS-WEB-008).
  if public.current_role() is distinct from 'admin' then
    raise exception 'only an admin may change a user''s role';
  end if;
  -- SECURITY DEFINER skips the policies below, so check here too.
  if not public.mfa_ok() then
    raise exception 'enter your two-factor code first';
  end if;
  if new_role not in ('admin', 'operator', 'guest') then
    raise exception 'role must be admin, operator, or guest';
  end if;
  update public.profiles set role = new_role where id = target_user;
end;
$$;

drop policy if exists "profiles: second factor" on public.profiles;
create policy "profiles: second factor" on public.profiles
  as restrictive for all to authenticated using (public.mfa_ok());

drop policy if exists "ingest_tokens: second factor" on public.ingest_tokens;
create policy "ingest_tokens: second factor" on public.ingest_tokens
  as restrictive for all to authenticated using (public.mfa_ok());

drop policy if exists "jobs: second factor" on public.jobs;
create policy "jobs: second factor" on public.jobs
  as restrictive for all to authenticated using (public.mfa_ok());
