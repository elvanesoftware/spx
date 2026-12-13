-- SPX stats server update, December 2026. Run ONCE: Supabase > SQL Editor > New query > paste ALL of this > Run.
-- Safe to run again. It keeps all existing data and the owner password. It replaces supabase_add_errors.sql
-- (which was never run, so error reports from SPX 2.9.0 were being refused until now).
--
-- What it does:
--   1) lets SPX send error reports (only for people who said YES to anonymous stats: version, Windows build,
--      and the code line number - nothing else)
--   2) owner password lockout: after 10 wrong passwords in an hour, owner_stats refuses for the rest of the hour
--   3) public_totals(): two numbers for the counter on spxclean.com (PCs and space freed), nothing else

-- 1) allow the 'error' event
alter table public.events drop constraint if exists events_event_check;
alter table public.events add constraint events_event_check check (event in (
  'install','open','clean','auto_clean','old_windows','uninstall_program','uninstall_spx','error'));

-- 2) wrong-password log (hidden schema, only the functions below can touch it)
create table if not exists owner.failed_logins (at timestamptz not null default now());
create index if not exists failed_logins_at on owner.failed_logins (at);

-- owner_stats answers {"error": "wrong password"} or {"error": "locked"} instead of raising an error,
-- because an error would also undo the "remember this wrong try" step. SPX 2.9.1+ and the site's admin page
-- understand both answers.
create or replace function public.owner_stats(pass text) returns json
language plpgsql security definer set search_path = public, owner, extensions as $$
declare
  h text;
  fails int;
begin
  select count(*) into fails from owner.failed_logins where at > now() - interval '1 hour';
  if fails >= 10 then
    return json_build_object('error', 'locked');
  end if;
  select pass_hash into h from owner.secret where id = 1;
  if h is null or extensions.crypt(pass, h) <> h then
    insert into owner.failed_logins default values;
    delete from owner.failed_logins where at < now() - interval '1 day';
    perform pg_sleep(1);
    return json_build_object('error', 'wrong password');
  end if;
  return json_build_object(
    'installs',             (select count(distinct install_id) from events where event = 'install'),
    'users_total',          (select count(distinct install_id) from events),
    'active_today',         (select count(distinct install_id) from events where created_at >= date_trunc('day', now())),
    'active_7d',            (select count(distinct install_id) from events where created_at >= now() - interval '7 days'),
    'active_30d',           (select count(distinct install_id) from events where created_at >= now() - interval '30 days'),
    'uninstalled',          (select count(distinct install_id) from events where event = 'uninstall_spx'),
    'bytes_freed',          (select coalesce(sum(bytes), 0) from events
                              where event in ('clean','auto_clean','old_windows','uninstall_program')),
    'cleans',               (select count(*) from events where event in ('clean','auto_clean')),
    'opens',                (select count(*) from events where event = 'open'),
    'programs_uninstalled', (select count(*) from events where event = 'uninstall_program'),
    'versions', (select coalesce(json_agg(v order by v.n desc), '[]') from (
                   select version, count(*) as n from (
                     select distinct on (install_id) version from events
                     where event <> 'error'
                     order by install_id, created_at desc) latest
                   group by version) v),
    'daily', (select coalesce(json_agg(d order by d.day), '[]') from (
                select to_char(date_trunc('day', created_at), 'YYYY-MM-DD') as day,
                       count(distinct install_id) as users
                from events where created_at >= now() - interval '30 days'
                group by 1) d),
    'errors', (select coalesce(json_agg(e order by e.n desc), '[]') from (
                 select version, bytes as line, count(*) as n, count(distinct install_id) as users,
                        to_char(max(created_at), 'YYYY-MM-DD') as last
                 from events where event = 'error' and created_at >= now() - interval '30 days'
                 group by version, bytes) e)
  );
end $$;
revoke all on function public.owner_stats(text) from public;
grant execute on function public.owner_stats(text) to anon;

-- 3) the two public numbers for the website counter (no IDs, no dates, no versions)
create or replace function public.public_totals() returns json
language sql stable security definer set search_path = public as $$
  select json_build_object(
    'pcs', (select count(distinct install_id) from events),
    'bytes_freed', (select coalesce(sum(bytes), 0) from events
                    where event in ('clean','auto_clean','old_windows','uninstall_program')));
$$;
revoke all on function public.public_totals() from public;
grant execute on function public.public_totals() to anon;
