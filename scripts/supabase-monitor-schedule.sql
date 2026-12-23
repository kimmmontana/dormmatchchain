-- Runs the DormMatch escrow monitor every 5 minutes from Supabase Cron.
-- Run once in the production project's SQL editor. Safe to run again: it
-- replaces the job. It does not touch any DormMatch table.
--
-- First, in Supabase: Integrations > Vault > Add new secret
--   Name:   dormmatch_cron_secret
--   Secret: the same value as CRON_SECRET in Vercel
-- Keep the value out of this file and out of the SQL editor.

create extension if not exists pg_cron with schema pg_catalog;
create extension if not exists pg_net with schema extensions;

do $$
begin
  if not exists (select 1 from vault.secrets where name = 'dormmatch_cron_secret') then
    raise exception 'Add the Vault secret dormmatch_cron_secret first.';
  end if;
end $$;

select cron.schedule(
  'dormmatch-escrow-monitor',
  '*/5 * * * *',
  $$
  select net.http_get(
    url := 'https://www.dormmatch.xyz/escrow/monitor/run/',
    headers := jsonb_build_object('Authorization', 'Bearer ' || (
      select decrypted_secret from vault.decrypted_secrets where name = 'dormmatch_cron_secret')),
    timeout_milliseconds := 90000
  );
  $$
);

-- Supabase keeps every run's history forever, so drop it after 7 days.
select cron.schedule(
  'dormmatch-cron-history-cleanup',
  '0 3 * * *',
  $$ delete from cron.job_run_details where end_time < now() - interval '7 days' $$
);

-- Check it after 5 minutes. Want: status_code 200.
--   select created, status_code, left(content, 200) as answer, error_msg
--   from net._http_response order by created desc limit 5;
-- 401: the Vault value differs from Vercel's. 404: CRON_SECRET is missing in
-- Vercel, or it was not redeployed. 409: the audit found a problem.
--
-- Turn it off:
--   select cron.unschedule('dormmatch-escrow-monitor');
