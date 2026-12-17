-- Arusta Development · row-level security, storage buckets, defaults, nightly jobs.
-- Every table is locked by default. The app reads through these policies and changes
-- attendance only through the functions in 0003.

do $$
declare t text;
begin
  foreach t in array array[
    'stores', 'attendance_locations', 'store_hours', 'user_profiles', 'user_store_scopes', 'role_page_access',
    'employees', 'position_history', 'app_settings', 'audit_log', 'shift_templates', 'schedule_weeks',
    'schedule_cells', 'clock_codes', 'punches', 'attendance_corrections'
  ] loop
    execute format('alter table %I enable row level security', t);
    execute format('revoke all on %I from anon', t);
    execute format('grant select, insert, update, delete on %I to authenticated', t);
  end loop;
end $$;
revoke all on schedule_resolved from anon;
grant select on schedule_resolved to authenticated;

-- Drop and recreate policies so this file can be re-run.
do $$
declare r record;
begin
  for r in select policyname, tablename from pg_policies where schemaname = 'public' loop
    execute format('drop policy %I on %I', r.policyname, r.tablename);
  end loop;
end $$;

-- Stores: you see the stores in your scope, plus your own home store and stores you are rostered at.
create policy read on stores for select to authenticated using (
  can_store(id)
  or id = (select home_store_id from employees where id = my_employee_id())
  or exists (select 1 from schedule_cells c where c.store_id = stores.id and c.employee_id = my_employee_id())
);
create policy write on stores for all to authenticated using (is_setup_admin()) with check (is_setup_admin());

create policy read on attendance_locations for select to authenticated using (true);
create policy write on attendance_locations for all to authenticated using (is_setup_admin()) with check (is_setup_admin());

create policy read on store_hours for select to authenticated using (true);
create policy write on store_hours for all to authenticated using (is_setup_admin()) with check (is_setup_admin());

create policy read on shift_templates for select to authenticated using (true);
create policy write on shift_templates for all to authenticated using (is_setup_admin()) with check (is_setup_admin());

create policy read on role_page_access for select to authenticated using (true);
create policy write on role_page_access for all to authenticated using (my_role() = 'admin') with check (my_role() = 'admin');

create policy read on app_settings for select to authenticated using (true);
create policy write on app_settings for all to authenticated using (my_role() = 'admin') with check (my_role() = 'admin');

-- Logins: changed only through admin_create_login / admin_update_login.
create policy read on user_profiles for select to authenticated using (user_id = auth.uid() or is_setup_admin());
create policy read on user_store_scopes for select to authenticated using (user_id = auth.uid() or is_setup_admin());

create policy read on employees for select to authenticated using (can_employee(id));
create policy write on employees for all to authenticated using (is_setup_admin()) with check (is_setup_admin());

create policy read on position_history for select to authenticated using (can_employee(employee_id));

create policy read on audit_log for select to authenticated using (is_hr());

-- Schedule: managers edit stores in their scope; staff read their own rows and their store's week.
create policy read on schedule_cells for select to authenticated using (
  employee_id = my_employee_id() or can_store(store_id)
  or store_id = (select home_store_id from employees where id = my_employee_id())
);
create policy ins on schedule_cells for insert to authenticated with check (is_manager() and can_store(store_id));
create policy upd on schedule_cells for update to authenticated
  using (is_manager() and can_store(store_id)) with check (is_manager() and can_store(store_id));
create policy del on schedule_cells for delete to authenticated using (is_manager() and can_store(store_id));

create policy read on schedule_weeks for select to authenticated using (true);

-- Punches and corrections: read only here; written by the functions.
create policy read on punches for select to authenticated using (can_employee(employee_id));
create policy read on attendance_corrections for select to authenticated using (can_employee(employee_id));
-- clock_codes: no policy → nobody reads them directly.

-- Functions: only signed-in users may call them.
do $$
declare f record;
begin
  for f in
    select p.oid::regprocedure as sig from pg_proc p join pg_namespace n on n.oid = p.pronamespace
    where n.nspname = 'public' and p.prokind = 'f'
  loop
    execute format('revoke execute on function %s from public, anon', f.sig);
    execute format('grant execute on function %s to authenticated', f.sig);
  end loop;
end $$;
revoke execute on function deactivate_leavers() from authenticated;

-- ── Storage: private buckets, one folder per login ──────────────────────
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values
  ('selfies', 'selfies', false, 2097152, array['image/jpeg', 'image/png', 'image/webp']),
  ('evidence', 'evidence', false, 5242880, array['image/jpeg', 'image/png', 'image/webp', 'application/pdf']),
  ('profiles', 'profiles', false, 2097152, array['image/jpeg', 'image/png', 'image/webp'])
on conflict (id) do update set public = false, file_size_limit = excluded.file_size_limit,
  allowed_mime_types = excluded.allowed_mime_types;

-- Files live under "<login id>/…". You can see a file if it is yours or you may see its owner.
create or replace function can_see_user_files(p_folder text) returns boolean
language sql stable security definer set search_path = public as $$
  select p_folder = auth.uid()::text or exists (
    select 1 from user_profiles u join employees e on e.email = lower(u.email)
    where u.user_id::text = p_folder and is_manager() and can_employee(e.id)
  )
$$;
grant execute on function can_see_user_files(text) to authenticated;

drop policy if exists "arusta upload own" on storage.objects;
drop policy if exists "arusta read allowed" on storage.objects;
create policy "arusta upload own" on storage.objects for insert to authenticated with check (
  bucket_id in ('selfies', 'evidence', 'profiles') and (storage.foldername(name))[1] = auth.uid()::text
);
create policy "arusta read allowed" on storage.objects for select to authenticated using (
  bucket_id in ('selfies', 'evidence', 'profiles') and can_see_user_files((storage.foldername(name))[1])
);

-- ── Defaults ────────────────────────────────────────────────────────────
insert into app_settings (key, value) values
  ('ho_clock_enabled', 'true'),
  ('face_check_mode', '"shadow"'),
  ('gps_default_radius_m', '100')
on conflict (key) do nothing;

-- Role Access defaults (editable on the Role Access page).
insert into role_page_access (role, page)
select r::people_role, p from (values
  ('admin', 'home'), ('admin', 'schedule'), ('admin', 'clock'), ('admin', 'attendance'), ('admin', 'review'),
  ('admin', 'corrections'), ('admin', 'stores'), ('admin', 'templates'), ('admin', 'employees'),
  ('admin', 'users'), ('admin', 'roles'), ('admin', 'audit'),
  ('pt', 'home'), ('pt', 'schedule'), ('pt', 'clock'), ('pt', 'attendance'), ('pt', 'review'),
  ('pt', 'corrections'), ('pt', 'stores'), ('pt', 'templates'), ('pt', 'employees'), ('pt', 'users'), ('pt', 'audit'),
  ('ops_head', 'home'), ('ops_head', 'schedule'), ('ops_head', 'attendance'), ('ops_head', 'review'),
  ('ops_head', 'corrections'),
  ('am', 'home'), ('am', 'schedule'), ('am', 'clock'), ('am', 'attendance'), ('am', 'review'), ('am', 'corrections'),
  ('store_device', 'clock')
) v(r, p)
on conflict do nothing;

-- ── Nightly job: switch off leavers' logins (00:05 WIB = 17:05 UTC) ─────
create extension if not exists pg_cron;
select cron.unschedule(jobid) from cron.job where jobname = 'deactivate-leavers';
select cron.schedule('deactivate-leavers', '5 17 * * *', $$select public.deactivate_leavers()$$);
