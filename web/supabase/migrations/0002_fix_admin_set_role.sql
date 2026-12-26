-- web/supabase/migrations/0002_fix_admin_set_role.sql
--
-- SVCS-WEB-008: a signed-out caller could run admin_set_role() and make any
-- account an admin. Run this once in the Supabase SQL Editor of a project
-- that already has the schema. Safe to run more than once. A new project
-- only needs schema.sql.

create or replace function public.admin_set_role(target_user uuid, new_role text)
returns void
language plpgsql
security definer
set search_path = public
as $$
begin
  if public.current_role() is distinct from 'admin' then
    raise exception 'only an admin may change a user''s role';
  end if;
  if new_role not in ('admin', 'operator', 'guest') then
    raise exception 'role must be admin, operator, or guest';
  end if;
  update public.profiles set role = new_role where id = target_user;
end;
$$;

revoke execute on function public.admin_set_role(uuid, text) from public, anon;
grant execute on function public.admin_set_role(uuid, text) to authenticated;

-- Check that nobody used the hole. Every row listed should be someone you
-- made an admin yourself.
select id, display_name, role, created_at from public.profiles where role = 'admin';
