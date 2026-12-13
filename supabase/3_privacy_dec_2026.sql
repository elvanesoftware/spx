-- SPX stats server: privacy rules for error reports (12 Dec 2026). Run ONCE in Supabase > SQL Editor. Safe to run again.
--
-- 1) Error reports only from SPX 2.9.1 and newer. 2.9.1 asks "can SPX send anonymous usage stats?" with a text that
--    mentions error reports; 2.9.0 sent them under the old text, which didn't. "not valid" = only new rows are
--    checked; nothing already stored is touched.
-- 2) Error reports older than 12 months are deleted automatically (the privacy policy promises this). Runs after
--    each new event, so it needs no scheduler.

alter table public.events drop constraint if exists events_error_needs_291;
alter table public.events add constraint events_error_needs_291
  check (event <> 'error' or version <> '2.9.0') not valid;

create or replace function public.drop_old_error_reports() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  delete from public.events where event = 'error' and created_at < now() - interval '12 months';
  return null;
end $$;
revoke all on function public.drop_old_error_reports() from public;

drop trigger if exists drop_old_error_reports on public.events;
create trigger drop_old_error_reports after insert on public.events
  for each statement execute function public.drop_old_error_reports();
