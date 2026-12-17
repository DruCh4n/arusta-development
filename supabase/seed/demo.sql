-- Demo data for testing. All people, stores and logins here are made up.
-- Run with scripts/seed.sh, which fills in the demo password. Safe to re-run: it wipes demo rows first.

begin;

-- ── wipe ────────────────────────────────────────────────────────────────
delete from punches; delete from attendance_corrections; delete from clock_codes;
delete from schedule_weeks; delete from schedule_cells;
delete from auth.users where email like '%@arusta.demo';
delete from employees where email like '%@arusta.demo';
delete from attendance_locations; delete from store_hours; delete from stores; delete from shift_templates;

-- ── stores & locations ─────────────────────────────────────────────────
insert into stores (code, name, area, is_test) values
  ('SDR', 'Sudirman', 'Jakarta Central', false),
  ('KMG', 'Kemang', 'Jakarta South', false),
  ('BSD', 'BSD City', 'Tangerang', false),
  ('PRC', 'Practice Store', 'Sandbox', true);

insert into attendance_locations (name, kind, store_id, lat, lng, radius_m)
select s.name, 'store', s.id, v.lat, v.lng, 100
from stores s join (values
  ('SDR', -6.2146, 106.8220), ('KMG', -6.2607, 106.8136), ('BSD', -6.3016, 106.6528), ('PRC', -6.1950, 106.8230)
) v(code, lat, lng) on v.code = s.code;
insert into attendance_locations (name, kind, lat, lng, radius_m) values
  ('Head Office', 'office', -6.2250, 106.8090, 150),
  ('Training Room', 'training', -6.2300, 106.8000, 100);

insert into store_hours (store_id, isodow, open_time, close_time, closed)
select s.id, d, case when d >= 6 then '08:00'::time else '07:00'::time end, '22:00'::time, false
from stores s cross join generate_series(1, 7) d;

-- ── shift templates ────────────────────────────────────────────────────
insert into shift_templates (name, start_time, end_time, grace_minutes, color) values
  ('Opening', '06:00', '14:00', 10, '#2dd4bf'),
  ('Middle', '10:00', '18:00', 10, '#60a5fa'),
  ('Closing', '15:00', '23:00', 10, '#f59e0b'),
  ('Short AM', '07:00', '11:00', 10, '#a78bfa'),
  ('Short PM', '18:00', '22:00', 10, '#f472b6');

-- ── employees ──────────────────────────────────────────────────────────
insert into employees (full_name, email, kind, position, ho_role, home_store_id, hire_date, first_work_day, is_test)
select v.name, v.email, v.kind::emp_kind, v.pos::position_t, v.ho_role,
  (select id from stores where code = v.store), v.hired::date, v.hired::date, coalesce(v.store = 'PRC', false)
from (values
  ('Rina Wulandari', 'rina@arusta.demo', 'barista', 'Captain', null, 'SDR', '2023-02-01'),
  ('Budi Santoso', 'budi@arusta.demo', 'barista', 'FT', null, 'SDR', '2023-06-12'),
  ('Sari Indah', 'sari@arusta.demo', 'barista', 'PT', null, 'SDR', '2024-09-02'),
  ('Dimas Pratama', 'dimas@arusta.demo', 'barista', 'JB', null, 'SDR', '2024-03-18'),
  ('Ayu Lestari', 'ayu@arusta.demo', 'barista', 'Intern', null, 'SDR', '2026-10-01'),
  ('Fajar Nugroho', 'fajar@arusta.demo', 'barista', 'Captain', null, 'KMG', '2022-11-07'),
  ('Lestari Putri', 'lestari@arusta.demo', 'barista', 'FT', null, 'KMG', '2024-01-15'),
  ('Yoga Saputra', 'yoga@arusta.demo', 'barista', 'PT', null, 'KMG', '2025-05-05'),
  ('Nadia Rahma', 'nadia@arusta.demo', 'barista', 'JB', null, 'KMG', '2025-02-10'),
  ('Hendra Wijaya', 'hendra@arusta.demo', 'barista', 'FT', null, 'BSD', '2023-08-21'),
  ('Putri Amelia', 'putri@arusta.demo', 'barista', 'PT', null, 'BSD', '2025-07-01'),
  ('Agus Setiawan', 'agus@arusta.demo', 'barista', 'PT', null, 'BSD', '2025-11-03'),
  ('Tester Satu', 'tester@arusta.demo', 'barista', 'PT', null, 'PRC', '2026-01-01'),
  ('Maya Kusuma', 'maya@arusta.demo', 'ho', 'HO', 'People & Talent Lead', null, '2022-04-04'),
  ('Andre Halim', 'andre@arusta.demo', 'ho', 'HO', 'Finance Officer', null, '2024-05-20')
) v(name, email, kind, pos, ho_role, store, hired);

-- ── logins ─────────────────────────────────────────────────────────────
create or replace function pg_temp.login(p_email text, p_name text, p_role people_role, p_stores text[])
returns void language plpgsql as $$
declare v_id uuid := gen_random_uuid();
begin
  insert into auth.users (instance_id, id, aud, role, email, encrypted_password, email_confirmed_at,
    raw_app_meta_data, raw_user_meta_data, created_at, updated_at,
    confirmation_token, recovery_token, email_change, email_change_token_new, email_change_token_current,
    phone_change, phone_change_token, reauthentication_token)
  values ('00000000-0000-0000-0000-000000000000', v_id, 'authenticated', 'authenticated', p_email,
    extensions.crypt('__DEMO_PASSWORD__', extensions.gen_salt('bf')), now(),
    '{"provider":"email","providers":["email"]}', jsonb_build_object('name', p_name), now(), now(),
    '', '', '', '', '', '', '', '');
  insert into auth.identities (id, provider_id, user_id, identity_data, provider, last_sign_in_at, created_at, updated_at)
  values (gen_random_uuid(), v_id::text, v_id,
    jsonb_build_object('sub', v_id::text, 'email', p_email, 'email_verified', true), 'email', now(), now(), now());
  insert into user_profiles (user_id, email, display_name, people_role) values (v_id, p_email, p_name, p_role);
  insert into user_store_scopes (user_id, store_id) select v_id, id from stores where code = any(p_stores);
end $$;

select pg_temp.login('admin@arusta.demo', 'Demo Admin', 'admin', '{}');
select pg_temp.login('maya@arusta.demo', 'Maya Kusuma', 'pt', '{}');
select pg_temp.login('rudi.am@arusta.demo', 'Rudi (Area Manager)', 'am', '{SDR,KMG}');
select pg_temp.login('device.sudirman@arusta.demo', 'Sudirman counter', 'store_device', '{SDR}');
select pg_temp.login('rina@arusta.demo', 'Rina Wulandari', 'staff', '{}');
select pg_temp.login('budi@arusta.demo', 'Budi Santoso', 'staff', '{}');
select pg_temp.login('sari@arusta.demo', 'Sari Indah', 'staff', '{}');
select pg_temp.login('andre@arusta.demo', 'Andre Halim', 'staff', '{}');

-- ── schedule: last week, this week, next week ─────────────────────────
-- Each person gets a rotating pattern; one day off per week.
insert into schedule_cells (employee_id, work_date, store_id, template_id, is_day_off)
select e.id, d::date, e.home_store_id,
  case when (extract(isodow from d)::int + e.rn) % 7 = 0 then null
       else (select id from shift_templates t where t.name = (
         case when e.position in ('PT', 'JB', 'Intern') and e.rn % 2 = 0
              then (array['Short AM', 'Short PM'])[1 + (extract(doy from d)::int % 2)]
              else (array['Opening', 'Middle', 'Closing'])[1 + ((extract(doy from d)::int + e.rn) % 3)] end)) end,
  (extract(isodow from d)::int + e.rn) % 7 = 0
from (select *, row_number() over (order by email)::int as rn from employees where kind = 'barista') e
cross join generate_series(week_of(wib_today()) - 7, week_of(wib_today()) + 13, interval '1 day') d;

-- Today: make sure the demo login baristas have a shift around now, so clock-in can be tried.
update schedule_cells set template_id = null, is_day_off = false,
  start_time = date_trunc('hour', (now() at time zone 'Asia/Jakarta')::time + interval '30 minutes')::time,
  end_time = date_trunc('hour', (now() at time zone 'Asia/Jakarta')::time + interval '30 minutes')::time + interval '6 hours'
where work_date = wib_today()
  and employee_id in (select id from employees where email in ('rina@arusta.demo', 'budi@arusta.demo', 'sari@arusta.demo'))
  and date_trunc('hour', (now() at time zone 'Asia/Jakarta')::time + interval '30 minutes')::time < '17:00';

-- Lock last week (final).
insert into schedule_weeks (store_id, week_start, locked_at)
select id, week_of(wib_today()) - 7, now() from stores;

-- ── punches for past days (so reports have something to show) ────────
-- Mostly on time; a few late, one GPS issue, one missing clock-out, one absent.
insert into punches (employee_id, kind, at, work_date, schedule_cell_id, store_id, location_id, place, lat, lng,
                     distance_m, gps_flag, selfie_path, photo_flag, source, review_status, face_result, liveness, spoof)
select r.employee_id, k.kind,
  case when k.kind = 'in' then r.sched_start + make_interval(mins => m.in_off)
       else r.sched_end + make_interval(mins => m.out_off) end,
  r.work_date, r.cell_id, r.store_id,
  case when m.gps then null else l.id end, l.name,
  l.lat + case when m.gps then 0.01 else 0.0002 end, l.lng,
  case when m.gps then 1100 else 25 end, m.gps,
  null, false, 'store_code', case when m.gps then 'flagged' else 'ok' end, 'skipped', 'skipped', 'skipped'
from schedule_resolved r
join attendance_locations l on l.store_id = r.store_id
cross join lateral (select
  abs(hashtext(r.cell_id::text)) % 20 as h) hh
cross join lateral (select
  case when hh.h = 0 then 35 when hh.h = 1 then 12 when hh.h = 2 then 80 else -8 + hh.h % 7 end as in_off,
  case when hh.h = 3 then 40 else 2 + hh.h % 9 end as out_off,
  hh.h = 4 as gps,
  hh.h = 5 as no_out,
  hh.h = 6 as absent) m
cross join (values ('in'), ('out')) k(kind)
where not r.is_day_off and r.work_date < wib_today()
  and not m.absent and not (k.kind = 'out' and m.no_out);

-- Late clock-outs (more than 15 min after the end) wait for a review decision.
update punches p set late_out_status = 'pending'
from schedule_resolved r
where r.cell_id = p.schedule_cell_id and p.kind = 'out' and p.at > r.sched_end + interval '15 minutes';

commit;
