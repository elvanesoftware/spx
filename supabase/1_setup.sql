-- SPX stats server. Paste ALL of this into Supabase > SQL Editor > New query, then press Run.
-- BEFORE running: on the last line, replace  CHANGE-ME  with your own owner password (keep the quotes).

create extension if not exists pgcrypto with schema extensions;

-- 1) every anonymous event the app sends
create table if not exists public.events (
  id         bigserial primary key,
  install_id uuid not null,
  event      text not null check (event in ('install','open','clean','auto_clean','old_windows',
                                            'uninstall_program','uninstall_spx')),
  version    text check (length(version) <= 20),
  os_build   text check (length(os_build) <= 20),
  bytes      bigint not null default 0 check (bytes >= 0 and bytes < 10000000000000),
  created_at timestamptz not null default now()
);
create index if not exists events_created on public.events (created_at);
create index if not exists events_install on public.events (install_id);

-- the public app key may ONLY add events - never read, change or delete them
alter table public.events enable row level security;
revoke all on public.events from anon, authenticated;
grant insert (install_id, event, version, os_build, bytes) on public.events to anon;
grant usage on sequence public.events_id_seq to anon;
drop policy if exists "app can add events" on public.events;
create policy "app can add events" on public.events for insert to anon with check (true);

-- 2) the owner password, stored only as a one-way hash in a hidden schema
create schema if not exists owner;
revoke all on schema owner from public, anon, authenticated;
create table if not exists owner.secret (id int primary key default 1 check (id = 1), pass_hash text not null);

-- 3) the only way to read stats: give the right password
create or replace function public.owner_stats(pass text) returns json
language plpgsql security definer set search_path = public, owner, extensions as $$
declare
  h text;
begin
  select pass_hash into h from owner.secret where id = 1;
  if h is null or extensions.crypt(pass, h) <> h then
    perform pg_sleep(1);                      -- slows down password guessing
    raise exception 'wrong password';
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
                     order by install_id, created_at desc) latest
                   group by version) v),
    'daily', (select coalesce(json_agg(d order by d.day), '[]') from (
                select to_char(date_trunc('day', created_at), 'YYYY-MM-DD') as day,
                       count(distinct install_id) as users
                from events where created_at >= now() - interval '30 days'
                group by 1) d)
  );
end $$;
revoke all on function public.owner_stats(text) from public;
grant execute on function public.owner_stats(text) to anon;

-- 4) YOUR PASSWORD: replace CHANGE-ME below (keep the quotes), then Run
insert into owner.secret (id, pass_hash) values (1, extensions.crypt('CHANGE-ME', extensions.gen_salt('bf')))
on conflict (id) do update set pass_hash = excluded.pass_hash;
