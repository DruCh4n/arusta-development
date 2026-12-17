-- Arusta Development · actions (server-side; the app can only change attendance through these)

-- ── Helpers ─────────────────────────────────────────────────────────────
create or replace function hhmm(ts timestamptz) returns text
language sql immutable as $$ select to_char(ts at time zone 'Asia/Jakarta', 'HH24:MI') $$;

-- The shift a person can clock right now at a store: from 60 min before the start
-- until 60 min after the end (today's or an overnight shift from yesterday).
create or replace function current_cell(p_emp uuid, p_store uuid) returns schedule_resolved
language sql stable security definer set search_path = public as $$
  select r.* from schedule_resolved r
  where r.employee_id = p_emp and (p_store is null or r.store_id = p_store) and not r.is_day_off
    and r.work_date between wib_today() - 1 and wib_today()
    and now() between r.sched_start - interval '60 minutes' and r.sched_end + interval '60 minutes'
  order by r.sched_start desc
  limit 1
$$;

-- Nearest active attendance location that contains the point.
create or replace function location_at(p_lat double precision, p_lng double precision)
returns attendance_locations
language sql stable security definer set search_path = public as $$
  select l.* from attendance_locations l
  where l.active and p_lat is not null and p_lng is not null
    and distance_m(p_lat, p_lng, l.lat, l.lng) <= l.radius_m
  order by distance_m(p_lat, p_lng, l.lat, l.lng)
  limit 1
$$;

create or replace function setting(p_key text, p_default jsonb) returns jsonb
language sql stable security definer set search_path = public as $$
  select coalesce((select value from app_settings where key = p_key), p_default)
$$;

-- ── Store Clock In / Out (counter device) ───────────────────────────────
-- The counter screen asks for a personal code for someone rostered now.
create or replace function issue_clock_code(p_employee uuid, p_store uuid)
returns table (code text, expires_at timestamptz, employee_name text, shift_label text)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  c schedule_resolved;
  v_code text;
  alphabet constant text := 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
begin
  if my_role() not in ('admin', 'pt', 'ops_head', 'am', 'store_device') or not can_store(p_store) then
    raise exception 'This store is not on your list.';
  end if;
  c := current_cell(p_employee, p_store);
  if c.cell_id is null then
    raise exception 'No shift to clock right now. Clock-in opens 60 minutes before the shift.';
  end if;
  if on_leave(p_employee, c.work_date) then
    raise exception '% is on approved leave today.', (select full_name from employees where id = p_employee);
  end if;
  delete from clock_codes k where k.employee_id = p_employee and k.used_at is null;
  loop
    v_code := '';
    for i in 1..6 loop
      v_code := v_code || substr(alphabet, 1 + floor(random() * length(alphabet))::int, 1);
    end loop;
    exit when not exists (select 1 from clock_codes k where k.code = v_code);
  end loop;
  insert into clock_codes (code, employee_id, store_id, expires_at)
    values (v_code, p_employee, p_store, now() + interval '3 minutes');
  return query select v_code, now() + interval '3 minutes',
    (select full_name from employees where id = p_employee),
    hhmm(c.sched_start) || '–' || hhmm(c.sched_end);
end $$;

-- The person's own phone: code + GPS + selfie. In or out is decided by the schedule.
create or replace function clock_punch(
  p_code text, p_lat double precision, p_lng double precision, p_accuracy double precision, p_selfie text
) returns table (kind text, at timestamptz, place text, gps_flag boolean, message text)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_emp uuid := my_employee_id();
  k clock_codes;
  c schedule_resolved;
  v_kind text;
  v_loc attendance_locations;
  v_home attendance_locations;
  v_gps boolean;
  v_dist double precision;
  v_place text;
  v_late_out text := 'none';
  v_has_in boolean;
  v_has_out boolean;
begin
  if v_emp is null then raise exception 'Your login is not linked to an employee record. Ask the People team.'; end if;
  select * into k from clock_codes where code = upper(trim(p_code));
  if k.code is null or k.employee_id <> v_emp then raise exception 'This code is not yours. Tap your own name on the store screen.'; end if;
  if k.used_at is not null then raise exception 'This code was already used. Ask the store screen for a new one.'; end if;
  if k.expires_at < now() then raise exception 'This code has expired. Ask the store screen for a new one.'; end if;
  if p_selfie is not null and split_part(p_selfie, '/', 1) <> auth.uid()::text then
    raise exception 'Selfie upload is not yours.';
  end if;

  c := current_cell(v_emp, k.store_id);
  if c.cell_id is null then raise exception 'No shift to clock right now.'; end if;
  if on_leave(v_emp, c.work_date) then raise exception 'You are on approved leave today, so you can’t clock in.'; end if;

  select exists (select 1 from punches p where p.employee_id = v_emp and p.work_date = c.work_date and p.kind = 'in'),
         exists (select 1 from punches p where p.employee_id = v_emp and p.work_date = c.work_date and p.kind = 'out')
    into v_has_in, v_has_out;

  if not v_has_in then
    if now() > c.sched_end then
      raise exception 'The shift has ended. Ask for an Attendance Correction.';
    end if;
    v_kind := 'in';
  elsif v_has_out then
    raise exception 'You already clocked out of this shift.';
  else
    if now() < c.sched_end then
      raise exception 'Clock-out opens at %. Leaving early? Ask for an Attendance Correction.', hhmm(c.sched_end);
    end if;
    v_kind := 'out';
    if now() > c.sched_end + interval '15 minutes' then v_late_out := 'pending'; end if;
  end if;

  -- GPS: inside any attendance location clocks you there; outside all of them is a GPS Issue.
  v_loc := location_at(p_lat, p_lng);
  select * into v_home from attendance_locations l where l.store_id = c.store_id and l.active limit 1;
  if v_loc.id is not null then
    v_gps := false; v_place := v_loc.name;
    v_dist := distance_m(p_lat, p_lng, v_loc.lat, v_loc.lng);
  else
    v_gps := true;
    v_place := coalesce(v_home.name, (select name from stores where id = c.store_id));
    v_dist := case when p_lat is not null and v_home.id is not null
                   then distance_m(p_lat, p_lng, v_home.lat, v_home.lng) end;
  end if;

  update clock_codes set used_at = now() where code = k.code;

  insert into punches (employee_id, kind, work_date, schedule_cell_id, store_id, location_id, place,
                       lat, lng, accuracy_m, distance_m, gps_flag, selfie_path, photo_flag,
                       source, review_status, late_out_status)
  values (v_emp, v_kind, c.work_date, c.cell_id, c.store_id, v_loc.id, v_place,
          p_lat, p_lng, p_accuracy, v_dist, v_gps, p_selfie, p_selfie is null,
          'store_code', case when v_gps or p_selfie is null then 'flagged' else 'ok' end, v_late_out);

  return query select v_kind, now(), v_place, v_gps,
    case
      when v_kind = 'in' and now() > c.sched_start + make_interval(mins => c.grace_minutes)
        then 'Clocked in late. Paid from ' || hhmm(c.sched_start + make_interval(hours => ceil(extract(epoch from now() - c.sched_start) / 3600)::int)) || '.'
      when v_kind = 'in' then 'Clocked in. Have a good shift!'
      else 'Clocked out. Thank you!'
    end
    || case when v_gps then ' You were outside the store area, so this punch will be reviewed.' else '' end;
end $$;

-- Head office: anytime, anywhere, no shift. GPS only names a place when inside one.
create or replace function ho_punch(
  p_lat double precision, p_lng double precision, p_accuracy double precision, p_selfie text
) returns table (kind text, at timestamptz, place text)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_emp uuid := my_employee_id();
  v_kind text;
  v_loc attendance_locations;
begin
  if v_emp is null or (select e.kind from employees e where e.id = v_emp) <> 'ho' then
    raise exception 'Head office clock is for head office staff.';
  end if;
  if not (setting('ho_clock_enabled', 'true'::jsonb))::text::boolean then
    raise exception 'Head office clock is switched off.';
  end if;
  if on_leave(v_emp, wib_today()) then raise exception 'You are on approved leave today, so you can’t clock in.'; end if;
  if p_selfie is not null and split_part(p_selfie, '/', 1) <> auth.uid()::text then
    raise exception 'Selfie upload is not yours.';
  end if;
  select case when p.kind = 'in' then 'out' else 'in' end into v_kind
    from punches p where p.employee_id = v_emp and p.work_date = wib_today() order by p.at desc limit 1;
  v_kind := coalesce(v_kind, 'in');
  v_loc := location_at(p_lat, p_lng);
  insert into punches (employee_id, kind, work_date, location_id, place, lat, lng, accuracy_m,
                       selfie_path, photo_flag, source)
  values (v_emp, v_kind, wib_today(), v_loc.id, coalesce(v_loc.name, 'Anywhere'), p_lat, p_lng, p_accuracy,
          p_selfie, p_selfie is null, 'ho');
  return query select v_kind, now(), coalesce(v_loc.name, 'Anywhere');
end $$;

-- What the phone should offer right now.
create or replace function my_clock_state()
returns table (kind emp_kind, shift_label text, store_name text, next_action text, opens_at timestamptz, work_date date)
language plpgsql stable security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_emp uuid := my_employee_id();
  v_kind emp_kind;
  c schedule_resolved;
  v_in boolean; v_out boolean; v_last text;
begin
  if v_emp is null then return; end if;
  select e.kind into v_kind from employees e where e.id = v_emp;
  if on_leave(v_emp, wib_today()) then
    return query select v_kind, null::text, null::text, 'leave'::text, null::timestamptz, wib_today();
    return;
  end if;
  if v_kind = 'ho' then
    select p.kind into v_last from punches p where p.employee_id = v_emp and p.work_date = wib_today() order by p.at desc limit 1;
    return query select v_kind, null::text, null::text, case when v_last = 'in' then 'out' else 'in' end, null::timestamptz, wib_today();
    return;
  end if;
  c := current_cell(v_emp, null);
  if c.cell_id is null then
    -- next upcoming shift, for the "opens at" hint
    select r.* into c from schedule_resolved r
      where r.employee_id = v_emp and not r.is_day_off and r.sched_start > now()
      order by r.sched_start limit 1;
    return query select v_kind,
      case when c.cell_id is null then null else to_char(c.sched_start at time zone 'Asia/Jakarta', 'Dy DD Mon') || ' ' || hhmm(c.sched_start) || '–' || hhmm(c.sched_end) end,
      (select name from stores where id = c.store_id), 'none'::text,
      c.sched_start - interval '60 minutes', c.work_date;
    return;
  end if;
  select exists (select 1 from punches p where p.employee_id = v_emp and p.work_date = c.work_date and p.kind = 'in'),
         exists (select 1 from punches p where p.employee_id = v_emp and p.work_date = c.work_date and p.kind = 'out')
    into v_in, v_out;
  return query select v_kind, hhmm(c.sched_start) || '–' || hhmm(c.sched_end),
    (select name from stores where id = c.store_id),
    case when not v_in and now() <= c.sched_end then 'in'
         when not v_in then 'missed'
         when v_out then 'done'
         when now() < c.sched_end then 'wait_out'
         else 'out' end,
    case when v_in and not v_out then c.sched_end else c.sched_start - interval '60 minutes' end,
    c.work_date;
end $$;

-- ── Store Attendance Review ─────────────────────────────────────────────
create or replace function review_punch(p_punch uuid, p_action text) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare p punches;
begin
  select * into p from punches where id = p_punch;
  if p.id is null or not is_manager() or not can_employee(p.employee_id) then
    raise exception 'Not allowed.';
  end if;
  if p_action = 'reviewed' then
    update punches set review_status = 'reviewed', reviewed_by = auth.uid(), reviewed_at = now() where id = p_punch;
  elsif p_action in ('approve_late', 'reject_late') then
    update punches set late_out_status = case when p_action = 'approve_late' then 'approved' else 'rejected' end,
      late_out_by = auth.uid(), late_out_at = now() where id = p_punch;
  else
    raise exception 'Unknown action %', p_action;
  end if;
end $$;

-- ── Attendance Correction ───────────────────────────────────────────────
create or replace function request_correction(
  p_date date, p_in time, p_out time, p_reason text, p_photos text[]
) returns uuid
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare v_emp uuid := my_employee_id(); v_id uuid; ph text;
begin
  if v_emp is null then raise exception 'Your login is not linked to an employee record.'; end if;
  if p_date > wib_today() then raise exception 'You can only correct today or past days.'; end if;
  if p_in is null and p_out is null then raise exception 'Give the correct clock-in or clock-out time.'; end if;
  if coalesce(trim(p_reason), '') = '' then raise exception 'Give a reason.'; end if;
  if coalesce(cardinality(p_photos), 0) < 1 then raise exception 'Add at least one photo as evidence.'; end if;
  foreach ph in array p_photos loop
    if split_part(ph, '/', 1) <> auth.uid()::text then raise exception 'Photo upload is not yours.'; end if;
  end loop;
  if not exists (select 1 from schedule_cells c where c.employee_id = v_emp and c.work_date = p_date and not c.is_day_off) then
    raise exception 'You had no shift on that day.';
  end if;
  if exists (select 1 from attendance_corrections k where k.employee_id = v_emp and k.work_date = p_date and k.status = 'waiting') then
    raise exception 'You already have a correction waiting for that day.';
  end if;
  insert into attendance_corrections (employee_id, work_date, req_in, req_out, reason, photo_paths)
    values (v_emp, p_date, p_in, p_out, trim(p_reason), p_photos) returning id into v_id;
  return v_id;
end $$;

create or replace function withdraw_correction(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
begin
  update attendance_corrections set status = 'withdrawn', decided_at = now()
    where id = p_id and employee_id = my_employee_id() and status = 'waiting';
  if not found then raise exception 'Only your own waiting corrections can be withdrawn.'; end if;
end $$;

create or replace function decide_correction(p_id uuid, p_approve boolean, p_note text) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare k attendance_corrections;
begin
  select * into k from attendance_corrections where id = p_id;
  if k.id is null or not is_manager() or not can_employee(k.employee_id) then raise exception 'Not allowed.'; end if;
  if k.employee_id = my_employee_id() then raise exception 'You cannot decide your own correction.'; end if;
  if k.status <> 'waiting' then raise exception 'This correction was already decided.'; end if;
  if not p_approve and coalesce(trim(p_note), '') = '' then raise exception 'A rejection needs a note for the barista.'; end if;
  update attendance_corrections set status = case when p_approve then 'approved' else 'rejected' end,
    decided_by = auth.uid(), decided_at = now(), decision_note = nullif(trim(p_note), '')
    where id = p_id;
end $$;

-- ── Work Schedule ───────────────────────────────────────────────────────
create or replace function week_of(d date) returns date
language sql immutable as $$ select d - (extract(isodow from d)::int - 1) $$;

create or replace function guard_locked_week() returns trigger
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
begin
  if tg_op in ('UPDATE', 'DELETE') and exists (
    select 1 from schedule_weeks w where w.store_id = old.store_id and w.week_start = week_of(old.work_date) and w.locked_at is not null
  ) then raise exception 'This week is locked. A manager must unlock it first.'; end if;
  if tg_op in ('INSERT', 'UPDATE') and exists (
    select 1 from schedule_weeks w where w.store_id = new.store_id and w.week_start = week_of(new.work_date) and w.locked_at is not null
  ) then raise exception 'This week is locked. A manager must unlock it first.'; end if;
  if tg_op in ('INSERT', 'UPDATE') then new.updated_by := auth.uid(); new.updated_at := now(); end if;
  return coalesce(new, old);
end $$;
drop trigger if exists guard_locked_week on schedule_cells;
create trigger guard_locked_week before insert or update or delete on schedule_cells
  for each row execute function guard_locked_week();

create or replace function set_week_lock(p_store uuid, p_week date, p_lock boolean) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
begin
  if not is_manager() or not can_store(p_store) then raise exception 'Not allowed.'; end if;
  insert into schedule_weeks (store_id, week_start, locked_at, locked_by)
    values (p_store, week_of(p_week), case when p_lock then now() end, case when p_lock then auth.uid() end)
  on conflict (store_id, week_start) do update
    set locked_at = excluded.locked_at, locked_by = excluded.locked_by;
end $$;

-- Copies last week's cells into this week for people who have nothing there yet.
create or replace function copy_last_week(p_store uuid, p_week date) returns integer
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare n integer;
begin
  if not is_manager() or not can_store(p_store) then raise exception 'Not allowed.'; end if;
  insert into schedule_cells (employee_id, work_date, store_id, template_id, start_time, end_time, is_day_off)
  select c.employee_id, c.work_date + 7, c.store_id, c.template_id, c.start_time, c.end_time, c.is_day_off
  from schedule_cells c
  where c.store_id = p_store and c.work_date between week_of(p_week) - 7 and week_of(p_week) - 1
  on conflict (employee_id, work_date) do nothing;
  get diagnostics n = row_count;
  return n;
end $$;

-- ── Logins (Setup → Users) ──────────────────────────────────────────────
create or replace function admin_create_login(
  p_email text, p_password text, p_role people_role, p_name text, p_store_ids uuid[] default '{}'
) returns uuid
language plpgsql security definer set search_path = public, extensions as $$
#variable_conflict use_column
declare v_id uuid := gen_random_uuid(); v_email text := lower(trim(p_email));
begin
  if not is_setup_admin() then raise exception 'Only Admin and P&T can create logins.'; end if;
  if p_role = 'admin' and my_role() <> 'admin' then raise exception 'Only an Admin can create another Admin.'; end if;
  if length(coalesce(p_password, '')) < 8 then raise exception 'Password needs at least 8 characters.'; end if;
  if exists (select 1 from auth.users where email = v_email) then raise exception 'A login with this email already exists.'; end if;
  insert into auth.users (instance_id, id, aud, role, email, encrypted_password, email_confirmed_at,
    raw_app_meta_data, raw_user_meta_data, created_at, updated_at,
    confirmation_token, recovery_token, email_change, email_change_token_new, email_change_token_current,
    phone_change, phone_change_token, reauthentication_token)
  values ('00000000-0000-0000-0000-000000000000', v_id, 'authenticated', 'authenticated', v_email,
    crypt(p_password, gen_salt('bf')), now(),
    '{"provider":"email","providers":["email"]}', jsonb_build_object('name', p_name), now(), now(),
    '', '', '', '', '', '', '', '');
  insert into auth.identities (id, provider_id, user_id, identity_data, provider, last_sign_in_at, created_at, updated_at)
  values (gen_random_uuid(), v_id::text, v_id,
    jsonb_build_object('sub', v_id::text, 'email', v_email, 'email_verified', true), 'email', now(), now(), now());
  insert into user_profiles (user_id, email, display_name, people_role) values (v_id, v_email, p_name, p_role);
  insert into user_store_scopes (user_id, store_id) select v_id, unnest(coalesce(p_store_ids, '{}'));
  return v_id;
end $$;

create or replace function admin_update_login(
  p_user uuid, p_role people_role, p_active boolean, p_store_ids uuid[], p_password text default null
) returns void
language plpgsql security definer set search_path = public, extensions as $$
#variable_conflict use_column
begin
  if not is_setup_admin() then raise exception 'Only Admin and P&T can change logins.'; end if;
  if (p_role = 'admin' or (select people_role from user_profiles where user_id = p_user) = 'admin')
     and my_role() <> 'admin' then raise exception 'Only an Admin can change an Admin.'; end if;
  if p_user = auth.uid() and (not p_active or p_role <> 'admin') and my_role() = 'admin' then
    raise exception 'You cannot remove your own Admin access.';
  end if;
  update user_profiles set people_role = p_role, active = p_active where user_id = p_user;
  update auth.users set banned_until = case when p_active then null else 'infinity'::timestamptz end,
    updated_at = now() where id = p_user;
  delete from user_store_scopes where user_id = p_user;
  insert into user_store_scopes (user_id, store_id) select p_user, unnest(coalesce(p_store_ids, '{}'));
  if p_password is not null then
    if length(p_password) < 8 then raise exception 'Password needs at least 8 characters.'; end if;
    update auth.users set encrypted_password = crypt(p_password, gen_salt('bf')), updated_at = now() where id = p_user;
  end if;
end $$;

-- Anyone can change their own password from Profile (Supabase auth also allows this).
-- Leavers: switch the login off the day after the last working day. Runs nightly.
create or replace function deactivate_leavers() returns integer
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare n integer;
begin
  with gone as (
    update user_profiles u set active = false
    from employees e
    where e.email = lower(u.email) and e.last_work_day < wib_today() and u.active
    returning u.user_id
  )
  update auth.users a set banned_until = 'infinity' from gone where a.id = gone.user_id;
  get diagnostics n = row_count;
  update employees set active = false where last_work_day < wib_today() and active;
  return n;
end $$;

-- What the signed-in person is: role, pages, employee link.
create or replace function whoami()
returns table (user_id uuid, email text, display_name text, people_role people_role,
               employee_id uuid, employee_kind emp_kind, emp_position position_t, pages text[], store_ids uuid[])
language sql stable security definer set search_path = public as $$
  select u.user_id, u.email, coalesce(e.full_name, u.display_name), u.people_role,
    e.id, e.kind, e.position,
    coalesce((select array_agg(page order by page) from role_page_access r where r.role = u.people_role), '{}'),
    coalesce((select array_agg(store_id) from user_store_scopes s where s.user_id = u.user_id), '{}')
  from user_profiles u
  left join employees e on e.email = lower(u.email) and e.active
  where u.user_id = auth.uid() and u.active
$$;
